//! THE decision of how a dict view call is evaluated (#543).
//!
//! CPython's view holds its dict (`Objects/dictobject.c::_PyDictView_New`) and every consumer reads the dict when it
//! consumes. The runtime's view is a COPY made at the call. This pre-pass decides, once per program and
//! syntactically, by the CPython code of the view's CONSUMER, which of four things each zero-argument `.keys()` /
//! `.values()` / `.items()` call becomes:
//!
//! * the copy (no entry in the map), only where the copy is what CPython reads: the consumer copies the view or reads
//!   no element before any other code can run (`list` / `tuple` / `sorted` / `str.join` / `list.extend` / a `*`
//!   spread into a list, tuple or call: `list_extend`, `PySequence_List`, `PySequence_Fast`; `str` / `repr` / `ascii`
//!   / `format` / `print` / an f-string field: `dictview_repr` copies first; `len` / a truth test: `dictview_len`; the
//!   builtins that inspect only the object: `type`, `isinstance`, `issubclass`, `callable`, `id`, `hash`, `hasattr`,
//!   `is`), AND no other argument of that consumer can run code between the call and the read;
//! * [`ViewMode::Live`]: a live iterable over the dict (`dictiter_new` / `dictiter_iternext*`), for a consumer that
//!   ITERATES while other code runs: a `for` iterable, a comprehension or generator-expression iterable, the
//!   iterable argument of `sum` / `min` / `max` / `any` / `all` / `set` / `frozenset` / `dict` / `enumerate` / `zip` /
//!   `map` / `filter` / `iter`, and of `sorted` when its other arguments run code;
//! * [`ViewMode::In`]: the right operand of `in` / `not in` (`dictkeys_contains` / `dictitems_contains` /
//!   `_PySequence_IterSearch`): decided on the dict, no view is built;
//! * [`ViewMode::Escape`]: everything else. The emitter wraps the call in `__pyViewEscape(...)`, which refuses a real
//!   dict view loudly at run time (another object's `keys()` passes unchanged): a view that is assigned, returned,
//!   stored or passed to a call that may keep it; an operand of a comparison or of set algebra; the receiver of an
//!   attribute or a subscript; a consumer above with an argument that may run code.
//!
//! The consumer must BE what its name says: a builtin name the program binds anywhere (a `def`, a class, an import,
//! a parameter, an assignment / loop / `with` / `except` / walrus / `del` / pattern target) is not the builtin, and a
//! METHOD consumes its argument only on a receiver that is a builtin value by its syntax (a str / bytes literal,
//! an f-string, a list / tuple / set / dict display or comprehension, or a call of an unbound builtin constructor):
//! on any other receiver the method may be the user's, which may keep the view.

use std::collections::{HashMap, HashSet};

use pyths_syntax::ast::*;
use pyths_syntax::operators::BinOp;
use pyths_syntax::walk::{for_each_child_body, for_each_child_expr, for_each_stmt_expr};

/// How one dict-view call is evaluated (a call with no entry is the copy).
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum ViewMode {
    /// refused at run time when the receiver is a real dict
    Escape,
    /// a live iterable over the dict
    Live,
    /// the right operand of `in` / `not in`: decided on the dict
    In,
}

/// How the PARENT uses an expression's value.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Use {
    /// kept, or handed to code that may keep it or run between its reads
    Escape,
    /// read at once, with no element read after other code ran: the copy is exact
    Snap,
    /// copied at once by a consumer that only iterates (`list`, `tuple`, `sorted`, `join`, `extend`, a `*` spread):
    /// the copy is exact, and so is the copy of `reversed(view)` (`dictreviter` read to its end with no code between)
    SnapIter,
    /// iterated while other code runs: the live iterable
    Live,
}

/// Builtins that read their ONE argument at once and run no code of the program before the read ends.
const SNAP1_FNS: &[&str] = &[
    "len", "bool", "str", "repr", "ascii", "type", "callable", "id", "hash",
];
/// Builtins that inspect only the OBJECT of their first argument (never an element): any other argument may run code.
const INSPECT_FNS: &[&str] = &["isinstance", "issubclass", "hasattr"];
/// Builtins that copy their one iterable argument before anything else runs.
const COPY_FNS: &[&str] = &["list", "tuple"];
/// Builtins that iterate their FIRST argument while code of the program may run (an element's hook, a key function).
const ITER0_FNS: &[&str] = &["sum", "any", "all", "set", "frozenset", "dict", "enumerate"];
/// Every builtin name this pre-pass reads as a consumer (a program binding of one makes it the program's).
const CONSUMER_FNS: &[&str] = &[
    "len",
    "bool",
    "str",
    "repr",
    "ascii",
    "type",
    "callable",
    "id",
    "hash",
    "isinstance",
    "issubclass",
    "hasattr",
    "list",
    "tuple",
    "sorted",
    "format",
    "print",
    "sum",
    "any",
    "all",
    "set",
    "frozenset",
    "dict",
    "enumerate",
    "min",
    "max",
    "zip",
    "map",
    "filter",
    "iter",
    "reversed",
];
/// Methods of a builtin receiver that copy their one argument before anything else runs.
const COPY_METHODS: &[&str] = &["join", "extend"];
const VIEWS: &[&str] = &["keys", "values", "items"];

/// The spans (start, end) of every zero-argument view call of `body` (every scope) that escapes its expression.
pub fn escaping_view_calls(body: &[Stmt]) -> HashSet<(usize, usize)> {
    view_modes(body)
        .into_iter()
        .filter(|(_, m)| *m == ViewMode::Escape)
        .map(|(k, _)| k)
        .collect()
}

/// The mode of every zero-argument view call of `body` (every scope) that is not the plain copy.
pub fn view_modes(body: &[Stmt]) -> HashMap<(usize, usize), ViewMode> {
    let mut bound = HashSet::new();
    bound_names(body, &mut bound);
    let cx = Cx {
        bound,
        probe: None,
        inplace_params: std::collections::HashMap::new(),
    };
    let inplace_params = inplace_callable_params(&cx, body);
    let cx = Cx {
        inplace_params,
        ..cx
    };
    let mut out = HashMap::new();
    stmts(&cx, body, &mut out);
    out
}

/// The program's own bindings (every scope, every binder form): a consumer name in this set is not the builtin.
struct Cx {
    bound: HashSet<String>,
    /// While deciding a helper's parameters: the parameter whose calls are judged like view calls.
    probe: Option<String>,
    /// module function name -> the positional indices / names of the parameters it only ever calls IN PLACE.
    inplace_params: std::collections::HashMap<String, Vec<(usize, String)>>,
}

impl Cx {
    fn builtin(&self, n: &str) -> bool {
        !self.bound.contains(n)
    }
    fn is_probe_call(&self, e: &Expr) -> bool {
        matches!((&self.probe, &e.kind), (Some(p), ExprKind::Call { func, .. })
            if matches!(&func.kind, ExprKind::Name(n) if n == p))
    }
    /// Is argument `i` (or keyword `kw`) of a call of `callee` a callable the callee only calls in place?
    fn inplace_arg(&self, callee: &str, i: Option<usize>, kw: Option<&str>) -> bool {
        self.inplace_params.get(callee).is_some_and(|ps| {
            ps.iter()
                .any(|(j, n)| Some(*j) == i || Some(n.as_str()) == kw)
        })
    }
}

/// The module's helper functions that only CALL a parameter, and only in place (`def _k(f): return repr(f())`): a
/// lambda passed there runs inside that call and its result is read at once (a `Snap` use), so a view the lambda's
/// body makes is the exact copy. Sound conditions, each checked: the helper is bound by ONE module-level plain
/// `def` and by nothing else (no decorator, not async, no other binder of the name anywhere); the parameter is
/// positional, never rebound, never read except as the callee of a call, never named inside a nested function,
/// lambda or class (no capture), and every such call is in place by this same pre-pass.
fn inplace_callable_params(
    cx: &Cx,
    body: &[Stmt],
) -> std::collections::HashMap<String, Vec<(usize, String)>> {
    let mut defs = std::collections::HashMap::new();
    let mut count = std::collections::HashMap::<String, usize>::new();
    binder_counts(body, &mut count);
    for s in body {
        if let StmtKind::FuncDef {
            name,
            params,
            body: fb,
            decorator_list,
            is_async,
            ..
        } = &s.kind
        {
            if decorator_list.is_empty() && !*is_async && count.get(name) == Some(&1) {
                defs.insert(name.clone(), (params.clone(), fb.clone()));
            }
        }
    }
    let mut out = std::collections::HashMap::new();
    for (name, (params, fb)) in defs {
        let mut inner = HashSet::new();
        bound_names(&fb, &mut inner);
        let mut ok = Vec::new();
        for (i, p) in params.iter().enumerate() {
            if p.is_args || p.is_kwargs || inner.contains(&p.name) {
                continue;
            }
            let (mut reads, mut calls, mut nested) = (0usize, 0usize, false);
            count_uses(&fb, &p.name, &mut reads, &mut calls, &mut nested, false);
            if nested || reads != calls || calls == 0 {
                continue;
            }
            let probe = Cx {
                bound: cx.bound.clone(),
                probe: Some(p.name.clone()),
                inplace_params: std::collections::HashMap::new(),
            };
            // (a probe call gets an entry exactly when its use is not `Snap`: any entry disqualifies the parameter)
            let mut esc = HashMap::new();
            stmts(&probe, &fb, &mut esc);
            let mut probe_spans = HashSet::new();
            probe_call_spans(&probe, &fb, &mut probe_spans);
            if probe_spans.iter().all(|sp| !esc.contains_key(sp)) {
                ok.push((i, p.name.clone()));
            }
        }
        if !ok.is_empty() {
            out.insert(name, ok);
        }
    }
    out
}

/// How many times each name is bound (every scope, every binder form; the function rule of `bound_names`).
fn binder_counts(body: &[Stmt], out: &mut std::collections::HashMap<String, usize>) {
    for s in body {
        let mut one = HashSet::new();
        bound_names(std::slice::from_ref(s), &mut one);
        for n in one {
            *out.entry(n).or_insert(0) += 1;
        }
    }
}

/// Count the reads of `p` (every `Name(p)`) and the reads that are the callee of a call; `nested`: a read inside a
/// nested def / lambda / class (a capture).
fn count_uses(
    body: &[Stmt],
    p: &str,
    reads: &mut usize,
    calls: &mut usize,
    nested: &mut bool,
    inner: bool,
) {
    fn ex(e: &Expr, p: &str, reads: &mut usize, calls: &mut usize, nested: &mut bool, inner: bool) {
        match &e.kind {
            ExprKind::Name(n) if n == p => {
                *reads += 1;
                if inner {
                    *nested = true;
                }
            }
            ExprKind::Call { func, .. } if matches!(&func.kind, ExprKind::Name(n) if n == p) => {
                *calls += 1
            }
            ExprKind::Lambda { .. } => {
                for_each_child_expr(e, &mut |c| ex(c, p, reads, calls, nested, true));
                return;
            }
            _ => {}
        }
        for_each_child_expr(e, &mut |c| ex(c, p, reads, calls, nested, inner));
    }
    for s in body {
        for_each_stmt_expr(s, &mut |e| ex(e, p, reads, calls, nested, inner));
        let deeper = inner
            || matches!(
                &s.kind,
                StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. }
            );
        for_each_child_body(s, &mut |b| count_uses(b, p, reads, calls, nested, deeper));
        if let StmtKind::FuncDef { body: b, .. } | StmtKind::ClassDef { body: b, .. } = &s.kind {
            count_uses(b, p, reads, calls, nested, true);
        }
    }
}

/// The spans of every call of the probe parameter.
fn probe_call_spans(cx: &Cx, body: &[Stmt], out: &mut HashSet<(usize, usize)>) {
    fn ex(cx: &Cx, e: &Expr, out: &mut HashSet<(usize, usize)>) {
        if cx.is_probe_call(e) {
            out.insert((e.span.start, e.span.end));
        }
        for_each_child_expr(e, &mut |c| ex(cx, c, out));
    }
    for s in body {
        for_each_stmt_expr(s, &mut |e| ex(cx, e, out));
        for_each_child_body(s, &mut |b| probe_call_spans(cx, b, out));
    }
}

const BUILTIN_CTORS: &[&str] = &[
    "list",
    "tuple",
    "set",
    "frozenset",
    "dict",
    "str",
    "bytes",
    "bytearray",
];

/// Is `e` a builtin value by its syntax alone (the receiver of an eager method that cannot be a user's method)?
fn builtin_receiver(cx: &Cx, e: &Expr) -> bool {
    match &e.kind {
        ExprKind::StringLiteral(_)
        | ExprKind::BytesLiteral(_)
        | ExprKind::FString { .. }
        | ExprKind::List(_)
        | ExprKind::Tuple(_)
        | ExprKind::Set(_)
        | ExprKind::Dict { .. }
        | ExprKind::ListComp { .. }
        | ExprKind::SetComp { .. }
        | ExprKind::DictComp { .. } => true,
        ExprKind::Call { func, .. } => {
            matches!(&func.kind, ExprKind::Name(n) if BUILTIN_CTORS.contains(&n.as_str()) && cx.builtin(n))
        }
        _ => false,
    }
}

/// Every Name inside a binding target (`a`, `a, *b`, `[x, y]`; an attribute / subscript target binds no name).
fn target_names(e: &Expr, out: &mut HashSet<String>) {
    match &e.kind {
        ExprKind::Name(n) => {
            out.insert(n.clone());
        }
        ExprKind::Tuple(xs) | ExprKind::List(xs) => xs.iter().for_each(|x| target_names(x, out)),
        ExprKind::Starred(x) => target_names(x, out),
        _ => {}
    }
}

fn params(ps: &[Param], out: &mut HashSet<String>) {
    out.extend(ps.iter().map(|p| p.name.clone()));
}

/// The binders inside expressions: a walrus target, a lambda's parameters, a comprehension's targets.
fn expr_binders(e: &Expr, out: &mut HashSet<String>) {
    match &e.kind {
        ExprKind::NamedExpr { target, .. } => target_names(target, out),
        ExprKind::Lambda { params: ps, .. } => params(ps, out),
        ExprKind::ListComp { generators, .. }
        | ExprKind::SetComp { generators, .. }
        | ExprKind::DictComp { generators, .. }
        | ExprKind::GeneratorExp { generators, .. } => {
            generators.iter().for_each(|g| target_names(&g.target, out))
        }
        _ => {}
    }
    for_each_child_expr(e, &mut |c| expr_binders(c, out));
}

fn bound_names(body: &[Stmt], out: &mut HashSet<String>) {
    for s in body {
        match &s.kind {
            StmtKind::Assign { targets, .. } => targets.iter().for_each(|t| target_names(t, out)),
            StmtKind::AugAssign { target, .. } | StmtKind::AnnAssign { target, .. } => {
                target_names(target, out)
            }
            StmtKind::For { target, .. } => target_names(target, out),
            StmtKind::FuncDef {
                name, params: ps, ..
            } => {
                out.insert(name.clone());
                params(ps, out);
            }
            StmtKind::ClassDef { name, .. } => {
                out.insert(name.clone());
            }
            StmtKind::Import { names } | StmtKind::ImportFrom { names, .. } => {
                for a in names {
                    // `import a.b` binds `a`; `from m import *` binds names the program does not spell: every
                    // consumer name is then possibly the module's
                    let n = a
                        .alias
                        .clone()
                        .unwrap_or_else(|| a.name.split('.').next().unwrap_or("").to_string());
                    if n == "*" {
                        // a standard-library module's star set is the table's; any other module's is unknown
                        let star = match &s.kind {
                            StmtKind::ImportFrom {
                                module, level: 0, ..
                            } => crate::linc::star_set(module),
                            _ => None,
                        };
                        let consumers = CONSUMER_FNS.iter().chain(BUILTIN_CTORS);
                        match star {
                            Some(set) => out.extend(
                                consumers.filter(|x| set.contains(x)).map(|x| x.to_string()),
                            ),
                            None => out.extend(consumers.map(|x| x.to_string())),
                        }
                    }
                    out.insert(n);
                }
            }
            StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => out.extend(ns.iter().cloned()),
            StmtKind::Del(ts) => ts.iter().for_each(|t| target_names(t, out)),
            StmtKind::With { items, .. } => {
                for it in items {
                    if let Some(v) = &it.optional_var {
                        target_names(v, out);
                    }
                }
            }
            StmtKind::Try { handlers, .. } => {
                out.extend(handlers.iter().filter_map(|h| h.name.clone()))
            }
            StmtKind::Match { cases, .. } => {
                // a pattern's capture names, read from its structure: every identifier it spells may bind
                for c in cases {
                    let dbg = format!("{:?}", c.pattern);
                    for n in CONSUMER_FNS.iter().chain(BUILTIN_CTORS) {
                        if dbg.contains(&format!("\"{n}\"")) {
                            out.insert(n.to_string());
                        }
                    }
                }
            }
            _ => {}
        }
        for_each_stmt_expr(s, &mut |e| expr_binders(e, out));
        for_each_child_body(s, &mut |b| bound_names(b, out));
        if let StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } = &s.kind {
            bound_names(body, out);
        }
    }
}

fn is_view_call(e: &Expr) -> bool {
    matches!(&e.kind, ExprKind::Call { func, args, kwargs, .. }
        if args.is_empty() && kwargs.is_empty()
            && matches!(&func.kind, ExprKind::Attribute { attr, .. } if VIEWS.contains(&attr.as_str())))
}

/// sweep18: the unbound call `dict.keys(x)` / `dict.values(x)` / `dict.items(x)` of the builtin `dict` (one plain
/// positional, no keyword): CPython's method descriptor (`Objects/descrobject.c` `descr_check`) then `dictkeys_new` /
/// `dictvalues_new` / `dictitems_new` -> `_PyDictView_New` over `x`'s own storage, never an override of its class.
/// Only its `Live` use gets an entry (emitted `__pyViewLiveOf`); every other use keeps the run-time refusal.
pub(crate) fn unbound_view_call(builtin_dict: bool, e: &Expr) -> Option<(&str, &Expr)> {
    let ExprKind::Call {
        func,
        args,
        kwargs,
        optional,
        ..
    } = &e.kind
    else {
        return None;
    };
    let ExprKind::Attribute {
        value,
        attr,
        optional: aopt,
        ..
    } = &func.kind
    else {
        return None;
    };
    if !builtin_dict
        || *optional
        || *aopt
        || !kwargs.is_empty()
        || args.len() != 1
        || !VIEWS.contains(&attr.as_str())
    {
        return None;
    }
    if matches!(args[0].kind, ExprKind::Starred(_))
        || !matches!(&value.kind, ExprKind::Name(n) if n == "dict")
    {
        return None;
    }
    Some((attr.as_str(), &args[0]))
}

/// Is the view call's receiver a FRESH dict (a display, a comprehension, a call of the unbound `dict`)? No other
/// reference to that dict exists and the view types expose none (`mapping` is off the table), so nothing can change
/// it: its copy is the live view wherever the view goes (CPython `dictviewobject.c` reads a dict nobody writes).
fn fresh_receiver(cx: &Cx, e: &Expr) -> bool {
    let ExprKind::Call { func, .. } = &e.kind else {
        return false;
    };
    let ExprKind::Attribute { value, .. } = &func.kind else {
        return false;
    };
    match &value.kind {
        ExprKind::Dict { .. } | ExprKind::DictComp { .. } => true,
        ExprKind::Call { func: f, .. } => {
            matches!(&f.kind, ExprKind::Name(n) if n == "dict" && cx.builtin(n))
        }
        _ => false,
    }
}

type Modes = HashMap<(usize, usize), ViewMode>;

fn stmts(cx: &Cx, body: &[Stmt], out: &mut Modes) {
    for s in body {
        match &s.kind {
            StmtKind::Expr(e) => visit(cx, e, Use::Snap, out),
            StmtKind::If {
                test, elif_clauses, ..
            } => {
                visit(cx, test, Use::Snap, out);
                for (t, _) in elif_clauses {
                    visit(cx, t, Use::Snap, out);
                }
            }
            StmtKind::While { test, .. } => visit(cx, test, Use::Snap, out),
            StmtKind::For {
                target,
                iter,
                is_async,
                ..
            } => {
                visit(cx, target, Use::Escape, out);
                // (`async for` iterates an ASYNC iterable, which a dict view is not: no live form)
                visit(
                    cx,
                    iter,
                    if *is_async { Use::Escape } else { Use::Live },
                    out,
                );
            }
            _ => for_each_stmt_expr(s, &mut |e| visit(cx, e, Use::Escape, out)),
        }
        for_each_child_body(s, &mut |b| stmts(cx, b, out));
        if let StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } = &s.kind {
            stmts(cx, body, out);
        }
    }
}

/// The body of a parameterless lambda passed where the helper `helper` only calls it in place.
fn lambda_body_inplace<'a>(
    cx: &Cx,
    helper: Option<&str>,
    a: &'a Expr,
    i: Option<usize>,
    kw: Option<&str>,
) -> Option<&'a Expr> {
    match (&a.kind, helper) {
        (ExprKind::Lambda { params, body }, Some(h))
            if params.is_empty() && cx.inplace_arg(h, i, kw) =>
        {
            Some(body)
        }
        _ => None,
    }
}

/// A literal constant: evaluating it and converting it to text run no code of the program.
fn is_const(e: &Expr) -> bool {
    matches!(
        &e.kind,
        ExprKind::IntLiteral(_)
            | ExprKind::BigIntLiteral(_)
            | ExprKind::FloatLiteral(_)
            | ExprKind::StringLiteral(_)
            | ExprKind::BytesLiteral(_)
            | ExprKind::BoolLiteral(_)
            | ExprKind::NoneLiteral
    )
}

/// EVALUATING the expression runs no code of the program: a literal, a name, a lambda (its body is not run).
fn eval_inert(e: &Expr) -> bool {
    is_const(e) || matches!(&e.kind, ExprKind::Name(_) | ExprKind::Lambda { .. })
}

/// A keyword argument whose evaluation runs no code of the program (`**mapping` reads the mapping's keys).
fn kw_inert(k: &Keyword) -> bool {
    k.name.is_some() && eval_inert(&k.value)
}

/// The use of each positional argument of a call of the unbound builtin `f` with `n` positional arguments (no `*`
/// among them) and the keyword values `kw`.
fn builtin_arg_use(f: &str, i: usize, args: &[Expr], kw: &[Keyword], parent: Use) -> Use {
    let n = args.len();
    let others_inert = || {
        args.iter()
            .enumerate()
            .all(|(j, a)| j == i || eval_inert(a))
            && kw.iter().all(kw_inert)
    };
    match f {
        _ if SNAP1_FNS.contains(&f) => {
            if n == 1 && kw.is_empty() {
                Use::Snap
            } else {
                Use::Escape
            }
        }
        _ if INSPECT_FNS.contains(&f) => {
            if i == 0 {
                Use::Snap
            } else {
                Use::Escape
            }
        }
        _ if COPY_FNS.contains(&f) => {
            if n == 1 && kw.is_empty() {
                Use::SnapIter
            } else {
                Use::Escape
            }
        }
        // `builtin_sorted` copies first (PySequence_List); `key` / `reverse` are evaluated after the view call
        "sorted" if i == 0 && n == 1 => {
            if others_inert() {
                Use::SnapIter
            } else {
                Use::Live
            }
        }
        "format" if i == 0 && n <= 2 && others_inert() => Use::Snap,
        // `builtin_print` writes its arguments in order: the text of an earlier one is made (and written to `file`)
        // before a later one is read, so every other positional must be a literal
        "print"
            if args.iter().enumerate().all(|(j, a)| j == i || is_const(a))
                && kw.iter().all(kw_inert) =>
        {
            Use::Snap
        }
        _ if ITER0_FNS.contains(&f) && i == 0 => Use::Live,
        // one positional: the iterable (two or more are compared with each other)
        "min" | "max" if n == 1 => Use::Live,
        "iter" if n == 1 => Use::Live,
        "zip" => Use::Live,
        "map" if i >= 1 => Use::Live,
        "filter" if i == 1 => Use::Live,
        // `dictreviter` over the view: exact only where its consumer copies it at once
        "reversed" if n == 1 && kw.is_empty() && parent == Use::SnapIter => Use::Snap,
        _ => Use::Escape,
    }
}

/// `use_`: how the parent uses this expression's value.
fn visit(cx: &Cx, e: &Expr, use_: Use, out: &mut Modes) {
    if use_ == Use::Live && unbound_view_call(cx.builtin("dict"), e).is_some() {
        out.insert((e.span.start, e.span.end), ViewMode::Live);
    }
    if (is_view_call(e) && !fresh_receiver(cx, e)) || cx.is_probe_call(e) {
        // (an optional call `d?.keys()` has no live form: its `Live` use is refused)
        let optional = matches!(&e.kind, ExprKind::Call { func, optional, .. }
            if *optional || matches!(&func.kind, ExprKind::Attribute { optional: true, .. }));
        match use_ {
            Use::Snap | Use::SnapIter => {}
            Use::Live if !optional && !cx.is_probe_call(e) => {
                out.insert((e.span.start, e.span.end), ViewMode::Live);
            }
            _ => {
                out.insert((e.span.start, e.span.end), ViewMode::Escape);
            }
        }
    }
    match &e.kind {
        ExprKind::Call {
            func, args, kwargs, ..
        } => {
            visit(cx, func, Use::Escape, out);
            let starred = args.iter().any(|a| matches!(a.kind, ExprKind::Starred(_)));
            // the consumer: an unbound builtin (or a runtime helper the parser synthesised for an f-string field),
            // or a method of a receiver that is a builtin value by its syntax
            enum C<'a> {
                Builtin(&'a str),
                Rt,
                CopyMethod,
                Other,
            }
            let c = match &func.kind {
                ExprKind::Name(n) if n.starts_with("$rt:") => C::Rt,
                ExprKind::Name(n) if CONSUMER_FNS.contains(&n.as_str()) && cx.builtin(n) => {
                    C::Builtin(n.as_str())
                }
                ExprKind::Attribute { value, attr, .. } if builtin_receiver(cx, value) => {
                    // (the set / dict methods that hash their argument's elements while they iterate --
                    // `update`, `union`, ... -- are not consumers here: refused)
                    if COPY_METHODS.contains(&attr.as_str()) {
                        C::CopyMethod
                    } else {
                        C::Other
                    }
                }
                _ => C::Other,
            };
            let helper = match &func.kind {
                ExprKind::Name(n) => Some(n.as_str()),
                _ => None,
            };
            for (i, a) in args.iter().enumerate() {
                if let Some(b) = lambda_body_inplace(cx, helper, a, Some(i), None) {
                    visit(cx, b, Use::Snap, out);
                    continue;
                }
                // a `*` argument is spread into the argument tuple where it stands (`list_extend`)
                if let ExprKind::Starred(x) = &a.kind {
                    visit(cx, x, Use::SnapIter, out);
                    continue;
                }
                let u = match c {
                    _ if starred => Use::Escape,
                    C::Builtin(f) => builtin_arg_use(f, i, args, kwargs, use_),
                    // an f-string conversion / format helper: the value first, then a literal or inert spec
                    C::Rt if i == 0 && args.iter().skip(1).all(eval_inert) && kwargs.is_empty() => {
                        Use::Snap
                    }
                    C::CopyMethod if args.len() == 1 && kwargs.is_empty() => Use::SnapIter,
                    _ => Use::Escape,
                };
                visit(cx, a, u, out);
            }
            for k in kwargs {
                match lambda_body_inplace(cx, helper, &k.value, None, k.name.as_deref()) {
                    Some(b) => visit(cx, b, Use::Snap, out),
                    None => visit(cx, &k.value, Use::Escape, out),
                }
            }
        }
        // an attribute or an item of a view (`d.keys().__iter__`, `.isdisjoint`, `.mapping`): not a consumer
        ExprKind::Attribute { value, .. } => visit(cx, value, Use::Escape, out),
        ExprKind::Subscript { value, index, .. } => {
            visit(cx, value, Use::Escape, out);
            visit(cx, index, Use::Escape, out);
        }
        ExprKind::Compare { left, comparisons } => {
            let ops_all = |f: fn(&BinOp) -> bool| comparisons.iter().all(|(op, _)| f(op));
            if comparisons.len() == 1 && ops_all(|op| matches!(op, BinOp::In | BinOp::NotIn)) {
                visit(cx, left, Use::Escape, out);
                let right = &comparisons[0].1;
                let optional = matches!(&right.kind, ExprKind::Call { func, optional, .. }
                    if *optional || matches!(&func.kind, ExprKind::Attribute { optional: true, .. }));
                if is_view_call(right) && !fresh_receiver(cx, right) && !optional {
                    // (its receiver is an ordinary expression)
                    out.insert((right.span.start, right.span.end), ViewMode::In);
                    for_each_child_expr(right, &mut |c| visit(cx, c, Use::Escape, out));
                } else {
                    // (a fresh dict's view: nothing can reach the dict, the copy is exact)
                    visit(
                        cx,
                        right,
                        if is_view_call(right) && !optional {
                            Use::Snap
                        } else {
                            Use::Escape
                        },
                        out,
                    );
                }
            } else if ops_all(|op| matches!(op, BinOp::Is | BinOp::IsNot)) {
                // identity reads no element
                visit(cx, left, Use::Snap, out);
                for (_, c) in comparisons {
                    visit(cx, c, Use::Snap, out);
                }
            } else {
                // `dictview_richcompare` runs the elements' `__hash__` / `__eq__` between reads: not ported
                visit(cx, left, Use::Escape, out);
                for (_, c) in comparisons {
                    visit(cx, c, Use::Escape, out);
                }
            }
        }
        ExprKind::BinOp { left, op, right } => {
            // `and` / `or` / `??`: the value is one of the operands, tested for truth first (`dictview_len`)
            let u = match op {
                BinOp::And | BinOp::Or | BinOp::NullishCoalesce
                    if matches!(use_, Use::Snap | Use::SnapIter) =>
                {
                    use_
                }
                _ => Use::Escape,
            };
            visit(cx, left, u, out);
            visit(cx, right, u, out);
        }
        ExprKind::UnaryOp { operand, op } => {
            let u = if matches!(op, pyths_syntax::operators::UnaryOp::Not) {
                Use::Snap
            } else {
                Use::Escape
            };
            visit(cx, operand, u, out);
        }
        ExprKind::IfExpr {
            test,
            body,
            else_body,
        } => {
            visit(cx, test, Use::Snap, out);
            visit(cx, body, use_, out);
            visit(cx, else_body, use_, out);
        }
        ExprKind::Starred(x) => visit(cx, x, Use::Escape, out),
        // a `*` element is spread where it stands: copied into a list / tuple (`list_extend`); a set display
        // hashes each element as it reads it (SET_UPDATE), which the copy cannot state: refused
        ExprKind::List(xs) | ExprKind::Tuple(xs) | ExprKind::Set(xs) => {
            let star = if matches!(&e.kind, ExprKind::Set(_)) {
                Use::Escape
            } else {
                Use::SnapIter
            };
            for x in xs {
                match &x.kind {
                    ExprKind::Starred(y) => visit(cx, y, star, out),
                    _ => visit(cx, x, Use::Escape, out),
                }
            }
        }
        ExprKind::FString { parts } => {
            for p in parts {
                if let FStringPart::Expr(x) = p {
                    visit(cx, x, Use::Snap, out);
                }
            }
        }
        ExprKind::ListComp { generators, .. }
        | ExprKind::SetComp { generators, .. }
        | ExprKind::DictComp { generators, .. }
        | ExprKind::GeneratorExp { generators, .. } => {
            // every iterable is iterated while the element, the conditions and the inner loops run (GET_ITER /
            // FOR_ITER); the element values are STORED (they escape)
            for g in generators {
                visit(cx, &g.target, Use::Escape, out);
                visit(cx, &g.iter, Use::Live, out);
                for c in &g.ifs {
                    visit(cx, c, Use::Snap, out);
                }
            }
            match &e.kind {
                ExprKind::ListComp { elt, .. }
                | ExprKind::SetComp { elt, .. }
                | ExprKind::GeneratorExp { elt, .. } => visit(cx, elt, Use::Escape, out),
                ExprKind::DictComp { key, value, .. } => {
                    visit(cx, key, Use::Escape, out);
                    visit(cx, value, Use::Escape, out);
                }
                _ => {}
            }
        }
        _ => for_each_child_expr(e, &mut |c| visit(cx, c, Use::Escape, out)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn escapes(src: &str) -> Vec<String> {
        let m = pyths_parser::parse(src).expect("parses");
        let mut v: Vec<String> = escaping_view_calls(&m.body)
            .into_iter()
            .map(|(a, b)| src[a..b].to_string())
            .collect();
        v.sort();
        v
    }

    #[test]
    fn test_view_escape_in_place_consumers_do_not_escape() {
        let src = "d = {}\nfor k in d.keys():\n    pass\nprint(list(d.items()), 'a' in d.keys(), len(d.values()))\n\
                   x = sorted(d.values())\ny = [k for k in d.items()]\nfor i, k in enumerate(d.keys()):\n    pass\n\
                   if d.keys():\n    pass\nw = ''.join(d.keys())\nv = list(k for k in d.keys())\n\
                   u = f'{d.keys()}'\ns = [*d.values()]\nq = 'a' in d.keys()\nr = d.items() is not None\n";
        assert_eq!(escapes(src), Vec::<String>::new());
    }

    fn modes(src: &str) -> Vec<(String, ViewMode)> {
        let m = pyths_parser::parse(src).expect("parses");
        let mut v: Vec<(usize, String, ViewMode)> = view_modes(&m.body)
            .into_iter()
            .map(|((a, b), md)| (a, src[a..b].to_string(), md))
            .collect();
        v.sort_by_key(|x| x.0);
        v.into_iter().map(|(_, s, m)| (s, m)).collect()
    }

    /// One mode per view call, by its consumer's CPython code: a consumer that iterates while other code runs gets
    /// the live iterable; `in` is decided on the dict; the copy stays only where it is what CPython reads.
    #[test]
    fn test_view_modes_by_consumer() {
        use ViewMode::*;
        let one = |src: &str| {
            let full = format!("d = {{}}\n{src}\n");
            let m = modes(&full);
            assert!(m.len() <= 1, "{full}: {m:?}");
            m.first().map(|x| x.1)
        };
        for (src, want) in [
            // iterated while a body / an element / a hook runs: live
            ("for k in d.keys():\n    pass", Some(Live)),
            ("x = [k for k in d.items()]", Some(Live)),
            ("x = {k for k in d.values() if k}", Some(Live)),
            ("x = [(a, b) for a in [1] for b in d.keys()]", Some(Live)),
            ("g = (k for k in d.keys())", Some(Live)),
            ("x = sum(d.values())", Some(Live)),
            ("x = sum(d.values(), f())", Some(Live)),
            ("x = min(d.values())", Some(Live)),
            ("x = max(d.items(), key=lambda kv: kv[1])", Some(Live)),
            ("x = any(d.values())", Some(Live)),
            ("x = set(d.keys())", Some(Live)),
            ("x = frozenset(d.keys())", Some(Live)),
            ("x = dict(d.items())", Some(Live)),
            ("e = enumerate(d.keys())", Some(Live)),
            ("z = zip(d.keys(), [1])", Some(Live)),
            ("m = map(str, d.values())", Some(Live)),
            ("f = filter(None, d.values())", Some(Live)),
            ("i = iter(d.values())", Some(Live)),
            ("x = sorted(d.items(), key=f())", Some(Live)),
            ("for k in (d.keys() if d else []):\n    pass", Some(Live)),
            // decided on the dict
            ("x = 'a' in d.keys()", Some(In)),
            ("x = 'a' not in d.values()", Some(In)),
            // the copy is what CPython reads: no entry
            ("x = list(d.keys())", None),
            ("x = tuple(d.items())", None),
            (
                "x = sorted(d.items(), key=lambda kv: kv[1], reverse=True)",
                None,
            ),
            ("x = len(d.keys())", None),
            ("print(d.keys())", None),
            ("print('k:', d.keys(), sep='')", None),
            ("x = str(d.values())", None),
            ("x = f'{d.keys()}{d.values()!r}'", None),
            ("x = ', '.join(d.keys())", None),
            ("x = [*d.values(), f()]", None),
            ("x = isinstance(d.keys(), f())", None),
            ("x = d.keys() is None", None),
            ("x = list(reversed(d.keys()))", None),
            ("x = len(d.keys() or [])", None),
            ("x = {'a': 1}.keys() == {'a'}", None),
            ("x = 'a' in {'a': 1}.keys()", None),
            ("if not d.keys():\n    pass", None),
            // other code may run between the call and the read, or the consumer is not ported: refused
            ("print(d.keys(), f())", Some(Escape)),
            ("print(x, d.keys())", Some(Escape)),
            ("print(d.keys(), **o)", Some(Escape)),
            ("x = d.keys() == {'a'}", Some(Escape)),
            ("x = d.keys() & {'a'}", Some(Escape)),
            ("x = d.keys() in [1]", Some(Escape)),
            ("x = d.keys().isdisjoint([])", Some(Escape)),
            ("x = set().union(d.keys())", Some(Escape)),
            ("x = {*d.keys()}", Some(Escape)),
            ("x = d.keys().__iter__()", Some(Escape)),
            ("x = d.keys()[0]", Some(Escape)),
            ("for k in reversed(d.keys()):\n    pass", Some(Escape)),
            ("for k in (d.keys() or []):\n    pass", Some(Escape)),
            ("x = min(d.keys(), 1)", Some(Escape)),
            ("x = iter(d.keys(), 1)", Some(Escape)),
            ("x = next(d.keys())", Some(Escape)),
            ("x = map(d.keys(), [1])", Some(Escape)),
            ("x = list(d.keys(), 1)", Some(Escape)),
            ("x = str(d.keys(), 'utf-8')", Some(Escape)),
            ("x = format(d.keys(), f())", Some(Escape)),
            ("s = set()\ns.update(d.keys())", Some(Escape)),
            (
                "async def a():\n    async for k in d.keys():\n        pass",
                Some(Escape),
            ),
            ("x = d?.keys()", Some(Escape)),
        ] {
            assert_eq!(one(src), want, "{src}");
        }
    }

    /// The consumer is the builtin only when the program does not bind its name, and an eager method only on a
    /// receiver that is a builtin value by its syntax (otherwise the method may be the user's and keep the view).
    #[test]
    fn test_view_escape_consumer_must_be_the_builtin() {
        let shadow = "def list(x):\n    return x\nd = {}\nks = list(d.keys())\n";
        assert_eq!(escapes(shadow), vec!["d.keys()".to_string()]);
        let user = "class W:\n    def join(self, x):\n        return x\nd = {}\nks = W().join(d.keys())\ns = set()\ns.update(d.values())\n";
        assert_eq!(
            escapes(user),
            vec!["d.keys()".to_string(), "d.values()".to_string()]
        );
        let lit = "d = {}\na = ', '.join(d.keys())\nc = [].extend(d.items())\n\
                   e = isinstance(d.keys(), type)\nf = type(d.values())\ng = callable(d.items())\n";
        assert_eq!(escapes(lit), Vec::<String>::new());
        // (a set method hashes the elements while it reads them: refused even on a builtin receiver)
        let hashing = "d = {}\nb = set().union(d.values())\n";
        assert_eq!(escapes(hashing), vec!["d.values()".to_string()]);
        let fresh = "a = [{'k': 1}.keys(), {k: 1 for k in 'ab'}.values(), dict(a=1).items()]\n";
        assert_eq!(escapes(fresh), Vec::<String>::new());
        let not_fresh = "def dict(**k):\n    return D\nD = {}\na = [dict(a=1).items()]\n";
        assert_eq!(escapes(not_fresh), vec!["dict(a=1).items()".to_string()]);
        let star_std = "from itertools import *\nd = {}\nks = list(d.keys())\n";
        assert_eq!(escapes(star_std), Vec::<String>::new());
        let star_other = "from mymod import *\nd = {}\nks = list(d.keys())\n";
        assert_eq!(escapes(star_other), vec!["d.keys()".to_string()]);
        for binder in [
            "for list in []:\n    pass\n",
            "import list\n",
            "with x as list:\n    pass\n",
            "f = lambda list: 0\n",
            "y = [list for list in []]\n",
            "(list := 1)\n",
        ] {
            let src = format!("{binder}d = {{}}\nks = list(d.keys())\n");
            assert_eq!(escapes(&src), vec!["d.keys()".to_string()], "{src}");
        }
    }

    /// A lambda passed to a module helper that only calls its parameter in place is consumed in place; a helper
    /// that returns, stores, captures or re-binds the call's result (or is rebound itself) is not.
    #[test]
    fn test_view_escape_inplace_helper_parameter() {
        let ok = "def _k(f):\n    try:\n        return repr(f())\n    except BaseException as e:\n        return str(e)\n\
                  d = {}\nr = _k(lambda: d.keys())\n";
        assert_eq!(escapes(ok), Vec::<String>::new());
        for bad in [
            "def _k(f):\n    return f()\n",
            "def _k(f):\n    r = f()\n    return repr(r)\n",
            "def _k(f):\n    g = f\n    return repr(g())\n",
            "def _k(f):\n    return lambda: repr(f())\n",
            "def _k(f):\n    f = 1\n    return repr(f())\n",
            "def _k(f):\n    return repr(f())\n_k = print\n",
            "import functools\n@functools.cache\ndef _k(f):\n    return repr(f())\n",
        ] {
            let src = format!("{bad}d = {{}}\nr = _k(lambda: d.keys())\n");
            assert_eq!(escapes(&src), vec!["d.keys()".to_string()], "{src}");
        }
    }

    fn js(src: &str) -> String {
        crate::codegen(&pyths_parser::parse(src).expect("parses"))
    }

    /// The emission wraps exactly the escaping calls (the run-time check refuses a real dict view there), and the
    /// counted `*` call of an entry with run-time bounds is emitted through `__lincStarArity`.
    #[test]
    fn test_view_escape_emission_wraps_only_the_escaping_calls() {
        let out = js("d = {'a': 1}\nks = d.keys()\nprint(list(d.values()))\n");
        assert_eq!(out.matches("__pyViewEscape(").count(), 1, "{out}");
        assert!(out.contains("__pyViewEscape(pyDictKeys"), "{out}");
        let star = js("import collections\nxs = [1, 2]\nc = collections.Counter(*xs)\n");
        assert!(
            star.contains("__lincStarArity(\"A\", \"collections\", \"Counter\", ["),
            "{star}"
        );
    }

    /// The paired controls `view_escape_off` / `linc_star_arity_off`: with the decision switched off, the escaping
    /// view is emitted bare and the `*` call is not counted, so the test above is RED.
    #[test]
    fn control_view_escape_off_and_star_arity_off_are_red() {
        crate::test_faults::set_thread(Some("view_escape_off"));
        let out = js("d = {'a': 1}\nks = d.keys()\n");
        crate::test_faults::set_thread(Some("linc_star_arity_off"));
        let star = js("import collections\nxs = [1, 2]\nc = collections.Counter(*xs)\n");
        crate::test_faults::set_thread(None);
        assert!(
            !out.contains("__pyViewEscape("),
            "the fault must emit the escaping view bare:\n{out}"
        );
        assert!(
            !star.contains("__lincStarArity("),
            "the fault must leave the `*` call uncounted:\n{star}"
        );
    }

    /// sweep18: the unbound `dict.items(x)` gets the live iterable ONLY where its consumer iterates; every other use
    /// (and a rebound `dict`, a keyword, a star, a second argument) has no entry (the run-time refusal stays).
    #[test]
    fn test_unbound_view_call_is_live_only_where_iterated() {
        use ViewMode::*;
        let one = |src: &str| {
            let full = format!("d = {{}}\n{src}\n");
            let m = modes(&full);
            assert!(m.len() <= 1, "{full}: {m:?}");
            m.first().map(|x| x.1)
        };
        for (src, want) in [
            ("for p in dict.items(d):\n    pass", Some(Live)),
            ("x = [k for k in dict.keys(d)]", Some(Live)),
            ("x = sum(dict.values(d))", Some(Live)),
            ("v = dict.items(d)", None),
            ("x = list(dict.items(d))", None),
            ("x = len(dict.keys(d))", None),
            ("x = 1 in dict.keys(d)", None),
            ("for p in dict.items(*[d]):\n    pass", None),
            ("for p in dict.items(d, 1):\n    pass", None),
            ("dict = 3\nfor p in dict.items(d):\n    pass", None),
        ] {
            assert_eq!(one(src), want, "{src}");
        }
        let out = js("d = {'a': 1}\nfor p in dict.items(d):\n    print(p)\n");
        assert!(out.contains("__pyViewLiveOf(\"items\", d)"), "{out}");
    }

    /// The paired control `view_live_of_off`: the unbound live call is emitted as before (the run-time refusal).
    #[test]
    fn control_view_live_of_off_is_red() {
        crate::test_faults::set_thread(Some("view_live_of_off"));
        let out = js("d = {'a': 1}\nfor p in dict.items(d):\n    print(p)\n");
        crate::test_faults::set_thread(None);
        assert!(
            !out.contains("__pyViewLiveOf("),
            "the fault must emit the unbound call bare:\n{out}"
        );
    }

    #[test]
    fn test_view_escape_kept_views_escape() {
        let src = "d = {}\nks = d.keys()\ndef f(m):\n    return m.items()\nxs = [d.values()]\ng = (k for k in d.keys())\n\
                   e = enumerate(d.keys())\nh(d.keys())\nc = d.keys() or []\nl = lambda: d.items()\n\
                   class A:\n    v = d.values()\n";
        // (the generator expression and `enumerate` hold CPython's own live iterator: not refused)
        let got = escapes(src);
        assert_eq!(got.len(), 7, "{got:?}");
        assert!(got.iter().all(|s| s.ends_with("()")));
    }
}
