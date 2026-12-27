//! The refused class and module forms: ONE table, read where the emitter produces the construct.
//!
//! Each row is a Python form the JavaScript backend cannot give CPython's behaviour for (no JavaScript
//! equivalent, or a lowering to a JavaScript construct whose semantics differ). The emitter refuses the form at
//! compile time with the row's key, naming the form and the supported alternative, instead of compiling it to a
//! silent difference or a JavaScript error. A form is refused only while its row is in [`REFUSED_FORMS`].
//!
//! The sinks that read the table (`emit.rs`):
//! - the class statement (`emit_class_def_q`): [`ClassFacts::check_class`] -- `__del__`, a dataclass
//!   `__post_init__`, a property accessor's parameters, a staticmethod / classmethod over a base property;
//! - the class-attribute store after the class body: [`ClassFacts::method_assign`];
//! - the static attribute read of the `asyncio` namespace: [`asyncio_exports`];
//! - the function-scope import that rebinds an executed class: [`KEY_LOCAL_IMPORT`].
//!
//! The deciding CPython code for each condition is named on its row's check.

use pyths_syntax::ast::*;
use std::collections::{HashMap, HashSet};

/// One refused form.
#[derive(Debug)]
pub struct RefusedForm {
    /// The diagnostic key (the first word of the message).
    pub key: &'static str,
    /// What is refused.
    pub form: &'static str,
    /// What to write instead.
    pub alternative: &'static str,
    /// The paired control that drops this row (a registered JS-emitter fault).
    pub drop_fault: &'static str,
}

pub const KEY_FINALIZER: &str = "class-form:del";
pub const KEY_POST_INIT: &str = "class-form:dataclass-post-init";
pub const KEY_INIT_FALSE: &str = "class-form:dataclass-init-false-no-default";
pub const KEY_ACCESSOR_PARAMS: &str = "class-form:accessor-params";
pub const KEY_STATIC_OVER_PROPERTY: &str = "class-form:static-over-property";
pub const KEY_METHOD_ASSIGN: &str = "class-form:method-assign";
pub const KEY_LOCAL_IMPORT: &str = "class-form:local-import-rebinds-class";
/// #763: a class of the module as the callable of `partial` / `starmap` / `defaultdict` / `accumulate`.
pub const KEY_CALLABLE_CLASS: &str = "callable-arg:class";
/// #771: an instance whose class defines `__call__`, in the same four places.
pub const KEY_CALLABLE_INSTANCE: &str = "callable-arg:callable-instance";
/// The `asyncio` row: its message key is the inclusion table's (`LINC:A:asyncio.<name>`).
pub const KEY_ASYNCIO: &str = "LINC:A:asyncio";

/// THE table of refused forms.
pub const REFUSED_FORMS: &[RefusedForm] = &[
    RefusedForm {
        key: KEY_FINALIZER,
        form: "a class that defines `__del__` (reference-count finalisation has no JavaScript equivalent; \
               the method would never be called)",
        alternative: "release the resource explicitly: a `close()` method, or a `with` block \
                      (`__enter__` / `__exit__`)",
        drop_fault: "narrow1_drop_684",
    },
    RefusedForm {
        key: KEY_POST_INIT,
        form: "a `@dataclass` class with a `__post_init__` method, its own or inherited (the generated \
               `__init__` does not call it)",
        alternative: "compute the derived fields in a `@classmethod` factory, or write a plain class with \
                      its own `__init__`",
        drop_fault: "narrow1_drop_680",
    },
    RefusedForm {
        key: KEY_INIT_FALSE,
        form: "a `@dataclass` field declared `field(init=False)` with neither `default` nor \
               `default_factory` (CPython leaves the attribute unset until a later store; `repr` and `==` \
               then raise `AttributeError`)",
        alternative: "give the field a `default` or a `default_factory`",
        drop_fault: "dcrest1_drop_init_false",
    },
    RefusedForm {
        key: KEY_ACCESSOR_PARAMS,
        form: "a property getter, setter or deleter with more parameters than the property passes \
               (getter and deleter: `self`; setter: `self, value`)",
        alternative: "give the accessor exactly those parameters, and use a method for a computation \
                      that takes arguments",
        drop_fault: "narrow1_drop_690",
    },
    RefusedForm {
        key: KEY_STATIC_OVER_PROPERTY,
        form: "a `staticmethod` or `classmethod` that overrides a base-class `property` of the same name",
        alternative: "give the subclass member another name, or override the property with a property",
        drop_fault: "narrow1_drop_691",
    },
    RefusedForm {
        key: KEY_METHOD_ASSIGN,
        form: "a function defined with `def` stored on a class after its body under the name of a builtin \
               method, called on an instance (`C.get = function`, `C().get()`; it is not bound as a method)",
        alternative: "define the method in the class body, or override it in a subclass",
        drop_fault: "narrow1_drop_686",
    },
    RefusedForm {
        key: KEY_ASYNCIO,
        form: "a name PythScribe's `asyncio` module does not export",
        alternative: "the `asyncio` module supports `run`, `gather`, `sleep`, `ensure_future`, \
                      `wait_first` and `gather_settled`",
        drop_fault: "narrow1_drop_683",
    },
    RefusedForm {
        key: KEY_LOCAL_IMPORT,
        form: "an `import` inside a function or class body that binds the name of a class the module \
               already defined (the class's calls elsewhere in the module stop constructing it)",
        alternative: "import under another name (`import math as m`)",
        drop_fault: "narrow1_drop_693",
    },
    RefusedForm {
        key: KEY_CALLABLE_CLASS,
        form: "a class as the callable of `functools.partial`, `itertools.starmap`, \
               `collections.defaultdict` or `itertools.accumulate` (the class is called without \
               constructing it)",
        alternative: "pass a function that constructs it: `lambda *a: A(*a)` (for `defaultdict`, \
                      `lambda: A()`)",
        drop_fault: "refuse1_drop_763",
    },
    RefusedForm {
        key: KEY_CALLABLE_INSTANCE,
        form: "an instance whose class defines `__call__` as the callable of `functools.partial`, \
               `itertools.starmap`, `collections.defaultdict` or `itertools.accumulate` (its `__call__` \
               is not called)",
        alternative: "pass a function that calls it: `lambda *a: t(*a)` (for `defaultdict`, \
                      `lambda: t()`)",
        drop_fault: "refuse1_drop_771",
    },
];

/// The four entry points whose callee argument #763 / #771 refuse: (module, name).
const CALLABLE_ENTRIES: &[(&str, &str)] = &[
    ("functools", "partial"),
    ("itertools", "starmap"),
    ("collections", "defaultdict"),
    ("itertools", "accumulate"),
];

/// What the pre-scan knows about one class statement of the module.
#[derive(Debug, Default, Clone)]
struct CallableClass {
    /// the bases written as plain names
    bases: Vec<String>,
    /// the body binds `__call__` (a `def` or an assignment)
    defines_call: bool,
    /// a base that is not a plain name, or `type` (a metaclass): what an instance is cannot be seen
    opaque_base: bool,
    /// a decorator other than `dataclass` (it may replace the class)
    other_decorator: bool,
    /// the classes its body defines
    nested: HashSet<String>,
}

/// The module facts the #763 / #771 check reads, computed once before emission.
#[derive(Debug, Default)]
struct CallableFacts {
    /// how many binding sites each name has in the whole module (every scope; over-counted, never under)
    binds: HashMap<String, usize>,
    /// `from M import n [as a]`: a -> (M, n)
    from_imports: HashMap<String, (String, String)>,
    /// `import M [as a]`: a -> M
    module_imports: HashMap<String, String>,
    /// every class statement, by name
    classes: HashMap<String, CallableClass>,
    /// `name = value` (one plain-name target), by name
    assigns: HashMap<String, Expr>,
    /// occurrences of each name as an expression (loads and stores)
    occurrences: HashMap<String, usize>,
    /// calls `name(...)` without keywords, by name
    kwless_calls: HashMap<String, usize>,
    /// the spans of the callee of `p = partial(X, ...)` whose name `p` is only ever called without keywords
    partial_alias_callees: HashSet<(usize, usize)>,
    /// the module binds `dataclass` names (the decorator names a dataclass)
    dataclass_names: HashSet<String>,
    /// the names a `def` binds (read only by the `refuse1_widen_functions` control)
    functions: HashSet<String>,
}

/// What a callee argument is, as far as the compiler can see.
enum CalleeKind {
    Class(String),
    Instance(String),
}

/// `field(init=False)` / `Field(init=False)` with neither `default` nor `default_factory` (nor a positional
/// default).
fn init_false_without_default(v: &Expr) -> bool {
    let ExprKind::Call {
        func, args, kwargs, ..
    } = &v.kind
    else {
        return false;
    };
    if !matches!(&func.kind, ExprKind::Name(n) if n == "field" || n == "Field") || !args.is_empty()
    {
        return false;
    }
    let has = |k: &str| kwargs.iter().any(|kw| kw.name.as_deref() == Some(k));
    kwargs.iter().any(|kw| {
        kw.name.as_deref() == Some("init") && matches!(kw.value.kind, ExprKind::BoolLiteral(false))
    }) && !has("default")
        && !has("default_factory")
}

/// The row of `key`, if the form is refused (a dropped row's control fault makes it `None`).
pub fn refused_form(key: &str) -> Option<&'static RefusedForm> {
    REFUSED_FORMS
        .iter()
        .find(|r| r.key == key)
        .filter(|r| !crate::test_faults::is_active(r.drop_fault))
}

/// The diagnostic for `construct`, an instance of the refused `form`: the key first.
pub fn message(form: &RefusedForm, key: &str, construct: &str) -> String {
    format!(
        "{key}: {construct}: {} is not supported by PythScribe; {}",
        form.form, form.alternative
    )
}

/// The diagnostic for `construct` under `key`, if that form is refused.
pub fn refusal(key: &str, construct: &str) -> Option<String> {
    refused_form(key).map(|f| message(f, key, construct))
}

/// The names the shipped `asyncio` module exports (`runtime/asyncio.js`, the file the runtime package maps
/// `./asyncio` to), read from its `export` declarations.
pub fn asyncio_exports() -> &'static HashSet<String> {
    static SET: std::sync::OnceLock<HashSet<String>> = std::sync::OnceLock::new();
    SET.get_or_init(|| js_export_names(include_str!("../../../runtime/asyncio.js")))
}

/// The names a module's `export function|const|let|class|var NAME` declarations bind.
fn js_export_names(src: &str) -> HashSet<String> {
    let mut out = HashSet::new();
    for line in src.lines() {
        let Some(rest) = line.trim_start().strip_prefix("export ") else {
            continue;
        };
        let rest = rest.strip_prefix("async ").unwrap_or(rest);
        let rest = [
            "function* ",
            "function ",
            "const ",
            "let ",
            "var ",
            "class ",
        ]
        .iter()
        .find_map(|kw| rest.strip_prefix(kw));
        if let Some(rest) = rest {
            let name: String = rest
                .chars()
                .take_while(|c| c.is_alphanumeric() || *c == '_' || *c == '$')
                .collect();
            if !name.is_empty() {
                out.insert(name);
            }
        }
    }
    out
}

/// How a class body binds a name.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum MemberKind {
    Property,
    Static,
    Class,
    Method,
    Value,
    Other,
}

#[derive(Debug, Default)]
struct ClassFact {
    /// the bases written as plain names, in order
    bases: Vec<String>,
    /// the first base (the `extends` slot), when it is a plain name
    first_base: Option<String>,
    members: HashMap<String, MemberKind>,
    nested: HashSet<String>,
    defines_post_init: bool,
}

/// The classes of the module the emitter has produced so far (source order; a later class of the same name
/// replaces an earlier one, as the binding does).
#[derive(Debug, Default)]
pub(crate) struct ClassFacts {
    classes: HashMap<String, ClassFact>,
    /// names bound ONLY by an undecorated `def` anywhere in the module (never assigned, imported, a
    /// parameter or a loop / `with` / `except` target)
    def_only: HashSet<String>,
    /// local names of `from dataclasses import dataclass as <name>`
    dataclass_aliases: HashSet<String>,
    /// #686: `C.name = f` stores not yet refused (name, diagnostic): refused once `.name(...)` is called on
    /// a receiver other than a class of the module
    pending_assigns: Vec<(String, String)>,
    /// method-table names called on a receiver other than a class of the module
    instance_called: HashSet<String>,
    /// #763 / #771: the module facts the callee-argument check reads
    callable: CallableFacts,
}

/// Visit every statement of `body` at any depth, nested `def` / `class` bodies included.
fn walk_all_stmts<'a>(body: &'a [Stmt], f: &mut dyn FnMut(&'a Stmt)) {
    pyths_syntax::walk::walk_stmts(body, &mut |s| {
        f(s);
        match &s.kind {
            StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } => {
                walk_all_stmts(body, f)
            }
            _ => {}
        }
    });
}

/// The names a binding target binds.
fn target_names(e: &Expr, out: &mut Vec<String>) {
    match &e.kind {
        ExprKind::Name(n) => out.push(n.clone()),
        ExprKind::Tuple(xs) | ExprKind::List(xs) => xs.iter().for_each(|x| target_names(x, out)),
        ExprKind::Starred(x) => target_names(x, out),
        _ => {}
    }
}

/// The names a `match` pattern captures.
fn pattern_names(p: &Pattern, out: &mut Vec<String>) {
    match p {
        Pattern::Capture(n) => out.push(n.clone()),
        Pattern::Star(Some(n)) => out.push(n.clone()),
        Pattern::As { pattern, name } => {
            out.push(name.clone());
            pattern_names(pattern, out);
        }
        Pattern::Keyword { pattern, .. } => pattern_names(pattern, out),
        Pattern::Class { args, .. } | Pattern::Sequence(args) | Pattern::Or(args) => {
            args.iter().for_each(|a| pattern_names(a, out))
        }
        Pattern::Mapping(items) => items.iter().for_each(|(_, a)| pattern_names(a, out)),
        Pattern::Wildcard | Pattern::Literal(_) | Pattern::Value(_) | Pattern::Star(None) => {}
    }
}

impl CallableFacts {
    fn scan(body: &[Stmt]) -> Self {
        let mut f = CallableFacts::default();
        let mut bound: Vec<String> = Vec::new();
        walk_all_stmts(body, &mut |s| {
            match &s.kind {
                StmtKind::FuncDef { name, params, .. } => {
                    bound.push(name.clone());
                    f.functions.insert(name.clone());
                    bound.extend(params.iter().map(|p| p.name.clone()));
                }
                StmtKind::ClassDef {
                    name,
                    bases,
                    body,
                    decorator_list,
                    ..
                } => {
                    bound.push(name.clone());
                    let mut c = CallableClass::default();
                    for b in bases {
                        match &b.kind {
                            ExprKind::Name(n) if n != "type" => c.bases.push(n.clone()),
                            _ => c.opaque_base = true,
                        }
                    }
                    c.other_decorator = !decorator_list.is_empty();
                    // (a dataclass decorator is checked once the module's names are known, below)
                    for st in body {
                        match &st.kind {
                            StmtKind::FuncDef { name: m, .. } if m == "__call__" => {
                                c.defines_call = true
                            }
                            StmtKind::Assign { targets, .. } => {
                                if targets.iter().any(
                                    |t| matches!(&t.kind, ExprKind::Name(m) if m == "__call__"),
                                ) {
                                    c.defines_call = true;
                                }
                            }
                            StmtKind::ClassDef { name: n, .. } => {
                                c.nested.insert(n.clone());
                            }
                            _ => {}
                        }
                    }
                    if !decorator_list.is_empty()
                        && decorator_list.iter().all(|d| {
                            let callee = match &d.kind {
                                ExprKind::Call { func, .. } => func.as_ref(),
                                _ => d,
                            };
                            matches!(&callee.kind, ExprKind::Name(n) if n == "dataclass")
                                || matches!(&callee.kind, ExprKind::Attribute { value, attr, .. }
                                    if attr == "dataclass"
                                        && matches!(&value.kind, ExprKind::Name(m) if m == "dataclasses"))
                        })
                    {
                        // the names are resolved below: `dataclass` must be the dataclasses import
                        c.other_decorator = false;
                        f.dataclass_names.insert(name.clone());
                    }
                    // two class statements of one name: neither is visible (the binding count says so too)
                    f.classes.insert(name.clone(), c);
                }
                StmtKind::Assign { targets, value } => {
                    for t in targets {
                        target_names(t, &mut bound);
                    }
                    if let [t] = targets.as_slice() {
                        if let ExprKind::Name(n) = &t.kind {
                            f.assigns.insert(n.clone(), value.clone());
                        }
                    }
                }
                StmtKind::AnnAssign { target, .. } | StmtKind::AugAssign { target, .. } => {
                    target_names(target, &mut bound)
                }
                StmtKind::For { target, .. } => target_names(target, &mut bound),
                StmtKind::With { items, .. } => items
                    .iter()
                    .filter_map(|i| i.optional_var.as_ref())
                    .for_each(|v| target_names(v, &mut bound)),
                StmtKind::Try { handlers, .. } => {
                    bound.extend(handlers.iter().filter_map(|h| h.name.clone()))
                }
                StmtKind::Match { cases, .. } => cases
                    .iter()
                    .for_each(|c| pattern_names(&c.pattern, &mut bound)),
                StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => bound.extend(ns.iter().cloned()),
                StmtKind::Del(ts) => ts.iter().for_each(|t| target_names(t, &mut bound)),
                StmtKind::Import { names } => {
                    for a in names {
                        let local = a.alias.clone().unwrap_or_else(|| {
                            a.name.split('.').next().unwrap_or(&a.name).to_string()
                        });
                        if a.alias.is_some() || !a.name.contains('.') {
                            f.module_imports
                                .insert(local.clone(), a.module_path().to_string());
                        }
                        bound.push(local);
                    }
                }
                StmtKind::ImportFrom { module, names, .. } => {
                    for a in names {
                        let local = a.alias.clone().unwrap_or_else(|| a.name.clone());
                        f.from_imports
                            .insert(local.clone(), (module.clone(), a.name.clone()));
                        bound.push(local);
                    }
                }
                _ => {}
            }
            pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| {
                pyths_syntax::walk::walk_expr(e, &mut |x| match &x.kind {
                    ExprKind::Name(n) => *f.occurrences.entry(n.clone()).or_default() += 1,
                    ExprKind::Lambda { params, .. } => {
                        bound.extend(params.iter().map(|p| p.name.clone()))
                    }
                    ExprKind::ListComp { generators, .. }
                    | ExprKind::SetComp { generators, .. }
                    | ExprKind::GeneratorExp { generators, .. }
                    | ExprKind::DictComp { generators, .. } => generators
                        .iter()
                        .for_each(|g| target_names(&g.target, &mut bound)),
                    ExprKind::NamedExpr { target, .. } => target_names(target, &mut bound),
                    ExprKind::Call { func, kwargs, .. } if kwargs.is_empty() => {
                        if let ExprKind::Name(n) = &func.kind {
                            *f.kwless_calls.entry(n.clone()).or_default() += 1;
                        }
                    }
                    _ => {}
                })
            });
        });
        for n in bound {
            *f.binds.entry(n).or_default() += 1;
        }
        // a `@dataclass` decorator counts only when `dataclass` is the dataclasses import
        let dc_ok = f.stable("dataclass")
            && f.from_imports.get("dataclass")
                == Some(&("dataclasses".to_string(), "dataclass".to_string()));
        let dc_mod_ok =
            f.module_imports.get("dataclasses").map(String::as_str) == Some("dataclasses");
        for name in std::mem::take(&mut f.dataclass_names) {
            if !(dc_ok || dc_mod_ok) {
                if let Some(c) = f.classes.get_mut(&name) {
                    c.other_decorator = true;
                }
            }
        }
        // `p = partial(X, ...)` with no construction keywords, `p` bound once and only ever called without
        // keywords (at least once): every call of `p` reaches the positional path
        let mut alias_callees = HashSet::new();
        for (p, v) in &f.assigns {
            let ExprKind::Call {
                func, kwargs, args, ..
            } = &v.kind
            else {
                continue;
            };
            if !kwargs.is_empty()
                || args.is_empty()
                || f.entry_of(func) != Some(("functools", "partial"))
                || !f.stable(p)
            {
                continue;
            }
            let calls = f.kwless_calls.get(p).copied().unwrap_or(0);
            // the occurrences of `p`: the assignment target, then one per kw-less call
            if calls >= 1 && f.occurrences.get(p).copied().unwrap_or(0) == calls + 1 {
                alias_callees.insert((func.span.start, func.span.end));
            }
        }
        f.partial_alias_callees = alias_callees;
        f
    }

    /// A name with exactly one binding site in the module.
    fn stable(&self, n: &str) -> bool {
        self.binds.get(n) == Some(&1)
    }

    /// The entry point a callee names (`partial`, `functools.partial`, `ft.partial`, an alias), if any.
    fn entry_of(&self, func: &Expr) -> Option<(&'static str, &'static str)> {
        let (m, n) = match &func.kind {
            ExprKind::Name(a) if self.stable(a) => {
                let (m, n) = self.from_imports.get(a)?;
                (m.as_str(), n.as_str())
            }
            ExprKind::Attribute {
                value,
                attr,
                optional: false,
            } => match &value.kind {
                ExprKind::Name(a) if self.stable(a) => {
                    (self.module_imports.get(a)?.as_str(), attr.as_str())
                }
                _ => return None,
            },
            _ => return None,
        };
        CALLABLE_ENTRIES
            .iter()
            .find(|(em, en)| *em == m && *en == n)
            .copied()
    }

    /// The class of the module `e` denotes: its name (the only binding), `Outer.Inner`, or a name bound once to one.
    fn class_of(&self, e: &Expr, depth: usize) -> Option<String> {
        if depth > 8 {
            return None;
        }
        let name = match &e.kind {
            ExprKind::Name(n) if self.stable(n) => {
                if self.classes.contains_key(n) {
                    n.clone()
                } else {
                    return self.class_of(self.assigns.get(n)?, depth + 1);
                }
            }
            ExprKind::Attribute {
                value,
                attr,
                optional: false,
            } => {
                let outer = self.class_of(value, depth + 1)?;
                if !self.classes.get(&outer)?.nested.contains(attr) || !self.stable(attr) {
                    return None;
                }
                attr.clone()
            }
            _ => return None,
        };
        let c = self.classes.get(&name)?;
        (!c.other_decorator).then_some(name)
    }

    /// Whether instances of the class `name` are callable: it or a base of the module binds `__call__`. `None`
    /// when a base cannot be seen.
    fn instances_callable(&self, name: &str) -> Option<bool> {
        let mut seen = HashSet::new();
        let mut stack = vec![name.to_string()];
        let mut found = false;
        while let Some(c) = stack.pop() {
            if !seen.insert(c.clone()) {
                continue;
            }
            let Some(fact) = self.classes.get(&c) else {
                // a base that is not a class of the module: a builtin or an import (only `object` is known to
                // add no `__call__`)
                if c == "object" {
                    continue;
                }
                return None;
            };
            if fact.opaque_base || !self.stable(&c) {
                return None;
            }
            found |= fact.defines_call;
            stack.extend(fact.bases.iter().cloned());
        }
        Some(found)
    }

    /// What the callee argument `e` is: a class of the module, or an instance of one whose instances are
    /// callable (the call of such a class, or a name bound once to either).
    fn callee_kind(&self, e: &Expr, depth: usize) -> Option<CalleeKind> {
        if depth > 8 {
            return None;
        }
        if let Some(c) = self.class_of(e, depth) {
            return Some(CalleeKind::Class(c));
        }
        // control: the refusal widened to functions (an ordinary `partial(f, 1)` is then refused)
        if crate::test_faults::is_active("refuse1_widen_functions") {
            if let ExprKind::Name(n) = &e.kind {
                if self.functions.contains(n) {
                    return Some(CalleeKind::Class(n.clone()));
                }
            }
        }
        match &e.kind {
            ExprKind::Call {
                func,
                optional: false,
                ..
            } => {
                let c = self.class_of(func, depth + 1)?;
                self.instances_callable(&c)?
                    .then_some(CalleeKind::Instance(c))
            }
            ExprKind::Name(n) if self.stable(n) => {
                match self.callee_kind(self.assigns.get(n)?, depth + 1)? {
                    CalleeKind::Instance(c) => Some(CalleeKind::Instance(c)),
                    // (a name bound to a class is `class_of`'s case)
                    CalleeKind::Class(_) => None,
                }
            }
            _ => None,
        }
    }

    /// The callee argument of an entry-point call.
    fn callee_arg<'a>(entry: &str, args: &'a [Expr], kwargs: &'a [Keyword]) -> Option<&'a Expr> {
        let pos = if entry == "accumulate" { 1 } else { 0 };
        if args[..pos.min(args.len())]
            .iter()
            .any(|a| matches!(a.kind, ExprKind::Starred(_)))
        {
            return None;
        }
        match args.get(pos) {
            Some(a) if !matches!(a.kind, ExprKind::Starred(_)) => Some(a),
            Some(_) => None,
            None if entry == "accumulate" => kwargs
                .iter()
                .find(|k| k.name.as_deref() == Some("func"))
                .map(|k| &k.value),
            None => None,
        }
    }
}

/// The accessor role of a decorated def: `property` / `getter` / `setter` / `deleter`.
fn accessor_role(decs: &[Expr]) -> Option<&'static str> {
    decs.iter().find_map(|d| match &d.kind {
        ExprKind::Name(n) if n == "property" => Some("property"),
        ExprKind::Attribute { value, attr, .. } if matches!(value.kind, ExprKind::Name(_)) => {
            match attr.as_str() {
                "setter" => Some("setter"),
                "getter" => Some("getter"),
                "deleter" => Some("deleter"),
                _ => None,
            }
        }
        _ => None,
    })
}

fn member_kind(decs: &[Expr]) -> MemberKind {
    if decs.is_empty() {
        return MemberKind::Method;
    }
    if accessor_role(decs).is_some() {
        return MemberKind::Property;
    }
    let named = |n: &str| {
        decs.iter()
            .any(|d| matches!(&d.kind, ExprKind::Name(x) if x == n))
    };
    if named("staticmethod") {
        MemberKind::Static
    } else if named("classmethod") {
        MemberKind::Class
    } else {
        MemberKind::Other
    }
}

fn is_property_call(e: &Expr) -> bool {
    matches!(&e.kind, ExprKind::Call { func, .. }
        if matches!(&func.kind, ExprKind::Name(n) if n == "property"))
}

impl ClassFacts {
    /// Record the module's `def`-only names (called once per module, before emission).
    pub(crate) fn scan_module(&mut self, body: &[Stmt]) {
        let mut defs = HashSet::new();
        let mut other = HashSet::new();
        scan_bindings(body, false, &mut defs, &mut other);
        self.def_only = defs.difference(&other).cloned().collect();
        self.callable = CallableFacts::scan(body);
        for st in body {
            if let StmtKind::ImportFrom { module, names, .. } = &st.kind {
                if module == "dataclasses" {
                    for a in names {
                        if let (true, Some(alias)) = (a.name == "dataclass", &a.alias) {
                            self.dataclass_aliases.insert(alias.clone());
                        }
                    }
                }
            }
        }
    }

    /// Whether a class decorator is an alias of `dataclasses.dataclass` (`@dc`, `@dc(...)`).
    pub(crate) fn is_dataclass_alias(&self, d: &Expr) -> bool {
        let callee = match &d.kind {
            ExprKind::Call { func, .. } => func.as_ref(),
            _ => d,
        };
        matches!(&callee.kind, ExprKind::Name(n) if self.dataclass_aliases.contains(n))
    }

    /// THE class sink: the refusals one class statement triggers (the key first in each), and the class's
    /// facts recorded for the classes after it.
    pub(crate) fn check_class(
        &mut self,
        name: &str,
        bases: &[Expr],
        body: &[Stmt],
        is_dataclass: bool,
    ) -> Vec<String> {
        let mut out = Vec::new();
        let mut fact = ClassFact {
            bases: bases
                .iter()
                .filter_map(|b| match &b.kind {
                    ExprKind::Name(n) => Some(n.clone()),
                    _ => None,
                })
                .collect(),
            first_base: bases.first().and_then(|b| match &b.kind {
                ExprKind::Name(n) => Some(n.clone()),
                _ => None,
            }),
            ..ClassFact::default()
        };
        for st in body {
            match &st.kind {
                StmtKind::FuncDef {
                    name: m,
                    params,
                    decorator_list,
                    ..
                } => {
                    fact.members.insert(m.clone(), member_kind(decorator_list));
                    if m == "__del__" {
                        out.extend(refusal(
                            KEY_FINALIZER,
                            &format!("class `{name}` defines `__del__`"),
                        ));
                    }
                    if m == "__post_init__" {
                        fact.defines_post_init = true;
                    }
                    // `Objects/descrobject.c`: property_descr_get calls fget(obj), property_descr_set
                    // fset(obj, value) or fdel(obj); any parameter beyond those is one CPython never passes.
                    if let Some(role) = accessor_role(decorator_list) {
                        let positional = params
                            .iter()
                            .filter(|p| !p.is_args && !p.is_kwargs && !p.kw_only)
                            .count();
                        let passed = if role == "setter" { 2 } else { 1 };
                        if positional > passed
                            || params.iter().any(|p| p.is_args || p.is_kwargs || p.kw_only)
                        {
                            out.extend(refusal(
                                KEY_ACCESSOR_PARAMS,
                                &format!(
                                    "the property {} `{name}.{m}` takes {} parameter(s)",
                                    if role == "property" { "getter" } else { role },
                                    params.len()
                                ),
                            ));
                        }
                    }
                }
                StmtKind::Assign { targets, value } => {
                    for t in targets {
                        if let ExprKind::Name(m) = &t.kind {
                            let kind = if is_property_call(value) {
                                MemberKind::Property
                            } else {
                                MemberKind::Value
                            };
                            fact.members.insert(m.clone(), kind);
                            if m == "__del__" {
                                out.extend(refusal(
                                    KEY_FINALIZER,
                                    &format!("class `{name}` binds `__del__`"),
                                ));
                            }
                            if m == "__post_init__" {
                                fact.defines_post_init = true;
                            }
                        }
                    }
                }
                StmtKind::AnnAssign {
                    target,
                    value: Some(v),
                    ..
                } => {
                    if let ExprKind::Name(m) = &target.kind {
                        fact.members.insert(m.clone(), MemberKind::Value);
                        // `Lib/dataclasses.py:_field_init`: an `init=False` field with no default and no
                        // factory gets no line in `__init__` (the attribute stays unset).
                        if is_dataclass && init_false_without_default(v) {
                            out.extend(refusal(
                                KEY_INIT_FALSE,
                                &format!("the field `{name}.{m}` is `init=False` with no default"),
                            ));
                        }
                    }
                }
                StmtKind::ClassDef { name: c, .. } => {
                    fact.members.insert(c.clone(), MemberKind::Other);
                    fact.nested.insert(c.clone());
                }
                _ => {}
            }
        }
        // `Lib/dataclasses.py:_process_class`: `has_post_init = hasattr(cls, _POST_INIT_NAME)`, own or
        // inherited (a base of this module, any depth, any position).
        if is_dataclass {
            let from = if fact.defines_post_init {
                Some(name.to_string())
            } else {
                self.post_init_ancestor(&fact.bases)
            };
            if let Some(from) = from {
                let construct = if from == name {
                    format!("dataclass `{name}` defines `__post_init__`")
                } else {
                    format!("dataclass `{name}` inherits `__post_init__` from `{from}`")
                };
                out.extend(refusal(KEY_POST_INIT, &construct));
            }
        }
        // `Objects/typeobject.c:type_new_set_attrs` stores the namespace in the new type's dict (no base
        // `__set__` runs); the emitter installs a staticmethod / classmethod's instance forwarder by a
        // JavaScript [[Set]] on the subclass prototype, which reaches the nearest accessor on the `extends`
        // (first-base) chain.
        for (m, kind) in &fact.members {
            if !matches!(kind, MemberKind::Static | MemberKind::Class) {
                continue;
            }
            if let Some(base) = self.first_chain_definer(fact.first_base.as_ref(), m) {
                if self.classes[&base].members.get(m) == Some(&MemberKind::Property) {
                    let what = if *kind == MemberKind::Static {
                        "staticmethod"
                    } else {
                        "classmethod"
                    };
                    out.extend(refusal(
                        KEY_STATIC_OVER_PROPERTY,
                        &format!("the {what} `{name}.{m}` overrides the property `{base}.{m}`"),
                    ));
                }
            }
        }
        self.classes.insert(name.to_string(), fact);
        out.sort();
        out
    }

    /// The nearest class of the module on the `extends` chain from `first` that binds `member`.
    fn first_chain_definer(&self, first: Option<&String>, member: &str) -> Option<String> {
        let mut seen = HashSet::new();
        let mut cur = first.cloned();
        while let Some(c) = cur {
            if !seen.insert(c.clone()) {
                return None;
            }
            let fact = self.classes.get(&c)?;
            if fact.members.contains_key(member) {
                return Some(c);
            }
            cur = fact.first_base.clone();
        }
        None
    }

    /// The first class of the module among `bases` (depth first, every base) that defines `__post_init__`.
    fn post_init_ancestor(&self, bases: &[String]) -> Option<String> {
        let mut seen = HashSet::new();
        let mut stack: Vec<String> = bases.iter().rev().cloned().collect();
        while let Some(b) = stack.pop() {
            if !seen.insert(b.clone()) {
                continue;
            }
            let Some(fact) = self.classes.get(&b) else {
                continue;
            };
            if fact.defines_post_init {
                return Some(b);
            }
            stack.extend(fact.bases.iter().rev().cloned());
        }
        None
    }

    /// Whether `e` denotes a class of the module: a class name, or `Outer.Inner` through nested classes.
    fn is_program_class(&self, e: &Expr) -> Option<String> {
        match &e.kind {
            ExprKind::Name(n) if self.classes.contains_key(n) => Some(n.clone()),
            ExprKind::Attribute { value, attr, .. } => {
                let outer = self.is_program_class(value)?;
                let leaf = outer.rsplit('.').next().unwrap_or(&outer).to_string();
                self.classes
                    .get(&leaf)
                    .filter(|f| f.nested.contains(attr))
                    .map(|_| format!("{outer}.{attr}"))
            }
            _ => None,
        }
    }

    /// THE class-attribute store sink: `C.name = f` where `C` is a class of the module, `f` a name bound
    /// only by a `def`, and `name` a builtin method name (`method_table`) the module calls on an instance
    /// (`Objects/funcobject.c:func_descr_get` binds it on an instance read; the call lowering routes
    /// `x.name(...)` to the builtin method's helper, which calls the stored function without the instance).
    /// The diagnostic is returned when the instance call was already seen, else held for `method_call`.
    pub(crate) fn method_assign(&mut self, target: &Expr, value: &Expr) -> Option<String> {
        let ExprKind::Attribute {
            value: obj,
            attr,
            optional: false,
        } = &target.kind
        else {
            return None;
        };
        let ExprKind::Name(f) = &value.kind else {
            return None;
        };
        if !self.def_only.contains(f) {
            return None;
        }
        crate::method_table::lookup(attr)?;
        let class = self.is_program_class(obj)?;
        let diag = refusal(
            KEY_METHOD_ASSIGN,
            &format!("`{class}.{attr} = {f}` stores the function `{f}` on the class `{class}`"),
        )?;
        if self.instance_called.contains(attr) {
            return Some(diag);
        }
        self.pending_assigns.push((attr.clone(), diag));
        None
    }

    /// THE method-call sink of #686: `x.name(...)` with `name` a builtin method name and `x` not a class of
    /// the module; returns the held store diagnostics for `name`.
    pub(crate) fn method_call(&mut self, func: &Expr) -> Vec<String> {
        let ExprKind::Attribute { value, attr, .. } = &func.kind else {
            return Vec::new();
        };
        if crate::method_table::lookup(attr).is_none() || self.is_program_class(value).is_some() {
            return Vec::new();
        }
        self.instance_called.insert(attr.clone());
        let (hit, keep) = std::mem::take(&mut self.pending_assigns)
            .into_iter()
            .partition(|(a, _)| a == attr);
        self.pending_assigns = keep;
        hit.into_iter().map(|(_, d)| d).collect()
    }

    /// THE callee-argument sink of #763 / #771, read at every call: `functools.partial`, `itertools.starmap`,
    /// `collections.defaultdict` or `itertools.accumulate` given a class of the module, or an instance whose
    /// class defines `__call__`, as its callable. CPython calls any callable there (`partial_vectorcall`,
    /// `starmap_next`, `defdict_missing`, `accumulate_next`: a type through `type_call`, an instance through
    /// `slot_tp_call`); the runtime calls the value as a JavaScript function, which a compiled class or instance
    /// is not. A `partial` is refused only where every call of it takes the positional path: no construction
    /// keywords, and called at once without keywords (`partial(A, 1)()`) or bound once to a name that is only
    /// ever called without keywords (a keyword call constructs the class / calls `__call__` today).
    pub(crate) fn callable_arg(
        &self,
        func: &Expr,
        args: &[Expr],
        kwargs: &[Keyword],
    ) -> Option<String> {
        let f = &self.callable;
        let (entry, eargs, ekw) = match &func.kind {
            ExprKind::Call {
                func: inner,
                args: ia,
                kwargs: ik,
                optional: false,
            } => {
                if f.entry_of(inner) != Some(("functools", "partial"))
                    || !kwargs.is_empty()
                    || !ik.is_empty()
                {
                    return None;
                }
                ("partial", ia.as_slice(), ik.as_slice())
            }
            _ => {
                let (_, n) = f.entry_of(func)?;
                if n == "partial"
                    && !f
                        .partial_alias_callees
                        .contains(&(func.span.start, func.span.end))
                {
                    return None;
                }
                (n, args, kwargs)
            }
        };
        let arg = CallableFacts::callee_arg(entry, eargs, ekw)?;
        let qual = CALLABLE_ENTRIES
            .iter()
            .find(|(_, n)| *n == entry)
            .map(|(m, n)| format!("{m}.{n}"))?;
        match f.callee_kind(arg, 0)? {
            CalleeKind::Class(c) => refusal(
                KEY_CALLABLE_CLASS,
                &format!("`{qual}` is given the class `{c}` as its callable"),
            ),
            CalleeKind::Instance(c) => refusal(
                KEY_CALLABLE_INSTANCE,
                &format!(
                    "`{qual}` is given an instance of `{c}` (which defines `__call__`) as its callable"
                ),
            ),
        }
    }
}

/// Collect every name an undecorated `def` binds (`defs`) and every name anything else binds (`other`), at
/// any depth. A def directly in a class body binds a class attribute, not a name: it is skipped.
fn scan_bindings(
    body: &[Stmt],
    in_class: bool,
    defs: &mut HashSet<String>,
    other: &mut HashSet<String>,
) {
    fn targets(e: &Expr, other: &mut HashSet<String>) {
        match &e.kind {
            ExprKind::Name(n) => {
                other.insert(n.clone());
            }
            ExprKind::Tuple(xs) | ExprKind::List(xs) => xs.iter().for_each(|x| targets(x, other)),
            ExprKind::Starred(x) => targets(x, other),
            _ => {}
        }
    }
    for st in body {
        match &st.kind {
            StmtKind::FuncDef {
                name,
                params,
                body,
                decorator_list,
                ..
            } => {
                if !in_class {
                    if decorator_list.is_empty() {
                        defs.insert(name.clone());
                    } else {
                        other.insert(name.clone());
                    }
                }
                for p in params {
                    other.insert(p.name.clone());
                }
                scan_bindings(body, false, defs, other);
            }
            StmtKind::ClassDef { name, body, .. } => {
                if !in_class {
                    other.insert(name.clone());
                }
                scan_bindings(body, true, defs, other);
            }
            StmtKind::Assign { targets: ts, .. } => {
                if !in_class {
                    ts.iter().for_each(|t| targets(t, other));
                }
            }
            StmtKind::AnnAssign { target, .. } | StmtKind::AugAssign { target, .. } => {
                if !in_class {
                    targets(target, other);
                }
            }
            StmtKind::Import { names } => {
                names.iter().for_each(|a| {
                    other.insert(a.alias.clone().unwrap_or_else(|| {
                        a.name.split('.').next().unwrap_or(&a.name).to_string()
                    }));
                })
            }
            StmtKind::ImportFrom { names, .. } => names.iter().for_each(|a| {
                other.insert(a.alias.clone().unwrap_or_else(|| a.name.clone()));
            }),
            _ => {}
        }
        // nested statement bodies (if / for / while / try / with / match) and their targets
        pyths_syntax::walk::for_each_child_body(st, &mut |b: &[Stmt]| {
            scan_bindings(b, in_class, defs, other)
        });
        if let StmtKind::For { target, .. } = &st.kind {
            targets(target, other);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn errors(src: &str) -> Vec<String> {
        let module = pyths_parser::parse(src).expect("parse");
        crate::codegen_inline_checked(&module).errors
    }

    fn refused_with(src: &str, key: &str) -> bool {
        errors(src)
            .iter()
            .any(|e| e.starts_with(key) && e[key.len()..].starts_with([':', '.']))
    }

    /// One witness per row: (key, source).
    const WITNESSES: &[(&str, &str)] = &[
        (
            KEY_FINALIZER,
            "class R:\n    def __del__(self):\n        print('del')\nr = R()\nr = None\n",
        ),
        (
            KEY_POST_INIT,
            "from dataclasses import dataclass\n@dataclass\nclass D:\n    x: int\n    def __post_init__(self):\n        self.x = -self.x\nprint(D(3).x)\n",
        ),
        (
            KEY_INIT_FALSE,
            "from dataclasses import dataclass, field\n@dataclass\nclass H:\n    a: int\n    b: int = field(init=False)\nprint(H(1))\n",
        ),
        (
            KEY_ACCESSOR_PARAMS,
            "class C:\n    @property\n    def v(self, a=1):\n        return a\nprint(C().v)\n",
        ),
        (
            KEY_STATIC_OVER_PROPERTY,
            "class B:\n    @property\n    def f(self):\n        return 1\nclass D(B):\n    @staticmethod\n    def f():\n        return 2\nprint(D.f())\n",
        ),
        (
            KEY_METHOD_ASSIGN,
            "class C:\n    def get(self):\n        return 5\ndef seven(self):\n    return 7\nC.get = seven\nprint(C().get())\n",
        ),
        (
            KEY_ASYNCIO,
            "import asyncio\nprint(asyncio.nosuchthing)\n",
        ),
        (
            KEY_LOCAL_IMPORT,
            "class k:\n    pass\nclass U:\n    def m(self):\n        import json as k\n        return k.dumps(1)\nprint(k(), U().m())\n",
        ),
        (
            KEY_CALLABLE_CLASS,
            "from functools import partial\nclass R:\n    def __init__(self, x):\n        self.x = x\nprint(partial(R, 3)().x)\n",
        ),
        (
            KEY_CALLABLE_INSTANCE,
            "import collections\nclass T:\n    def __call__(self, *a):\n        return 0\nprint(collections.defaultdict(T())['x'])\n",
        ),
    ];

    /// #763 / #771: every visible spelling at every entry point, (key, source).
    const CALLABLE_WITNESSES: &[(&str, &str)] = &[
        // the issue witnesses
        (KEY_CALLABLE_CLASS, "from itertools import starmap\nclass R:\n    def __init__(self, x):\n        self.x = x\nprint([r.x for r in starmap(R, [(2,), (5,)])])\n"),
        (KEY_CALLABLE_INSTANCE, "import itertools\nclass T:\n    def __call__(self, *a):\n        return 0\nprint(list(itertools.accumulate([1, 2, 3], T())))\n"),
        // a dataclass, an exception class, a nested class, a name bound once, the qualified and aliased entry
        (KEY_CALLABLE_CLASS, "from dataclasses import dataclass\nfrom collections import defaultdict\n@dataclass\nclass D:\n    x: int = 0\nprint(defaultdict(D)['k'])\n"),
        (KEY_CALLABLE_CLASS, "import itertools as it\nclass E(Exception):\n    pass\nprint(list(it.starmap(E, [(1,)])))\n"),
        (KEY_CALLABLE_CLASS, "from itertools import accumulate\nclass NS:\n    class R:\n        def __init__(self, *a):\n            pass\nprint(list(accumulate([1, 2], NS.R)))\n"),
        (KEY_CALLABLE_CLASS, "import functools\nclass R:\n    def __init__(self, x):\n        self.x = x\nal = R\nprint(functools.partial(al, 3)().x)\n"),
        (KEY_CALLABLE_CLASS, "from functools import partial as P\nclass R:\n    def __init__(self, x):\n        self.x = x\np = P(R, 3)\nprint(p().x, p().x)\n"),
        (KEY_CALLABLE_CLASS, "from itertools import accumulate\nclass R:\n    def __init__(self, *a):\n        pass\nprint(list(accumulate([1, 2], func=R)))\n"),
        // inside a function, a class defined after the function
        (KEY_CALLABLE_CLASS, "from functools import partial\ndef f():\n    return partial(Late, 4)()\nclass Late:\n    def __init__(self, x):\n        self.x = x\nprint(f().x)\n"),
        // a callable instance: a name bound once, inherited `__call__`, at partial and starmap
        (KEY_CALLABLE_INSTANCE, "from collections import defaultdict\nclass T:\n    def __call__(self):\n        return 0\nt = T()\nprint(defaultdict(t)['k'])\n"),
        (KEY_CALLABLE_INSTANCE, "from itertools import accumulate\nclass T:\n    def __call__(self, *a):\n        return 0\nclass T2(T):\n    pass\nprint(list(accumulate([1, 2], T2())))\n"),
        (KEY_CALLABLE_INSTANCE, "from functools import partial\nclass T:\n    def __call__(self, *a):\n        return 0\nprint(partial(T(), 1)())\n"),
        (KEY_CALLABLE_INSTANCE, "from itertools import starmap\nclass T:\n    def __call__(self, *a):\n        return 0\nt = T()\nprint(list(starmap(t, [(1,)])))\n"),
    ];

    /// #763 / #771 look-alikes that run on main and stay admitted.
    const CALLABLE_CONTROLS: &[&str] = &[
        // functions, lambdas, bound methods, partials, builtin types and functions
        "from functools import partial\nfrom itertools import starmap, accumulate\nfrom collections import defaultdict\ndef fn(*a):\n    return sum(a)\nlam = lambda *a: sum(a)\nclass K:\n    def m(self, *a):\n        return sum(a)\nk = K()\npf = partial(fn)\nprint(partial(fn, 3)(), partial(lam, 3)(), partial(k.m, 3)(), partial(pf, 3)())\nprint(list(starmap(fn, [(1, 2)])), list(accumulate([1, 2], k.m)), defaultdict(lam)['x'])\nprint(partial(int, base=2)('101'), defaultdict(list)['a'], defaultdict(int)['a'], list(starmap(pow, [(2, 3)])))\n",
        // keywords reach the class / `__call__` through the keyword path
        "from functools import partial\nclass R:\n    def __init__(self, x=0, y=0):\n        self.x = x + y\nprint(partial(R, x=3)().x)\nprint(partial(R, 1)(y=3).x)\np = partial(R, 1)\nprint(p(y=3).x)\nq = partial(R, 2)\nprint(q().x, q(y=1).x)\n",
        "from functools import partial\nclass T:\n    def __call__(self, *a, **k):\n        return 0\nprint(partial(T(), x=4)())\nt = T()\np = partial(t, 1)\nprint(p(y=2))\n",
        // an uncalled partial, a partial passed on
        "from functools import partial\nclass R:\n    def __init__(self, x):\n        self.x = x\np = partial(R, 1)\nprint('made')\ndef use(g):\n    return g\nuse(partial(R, 2))\n",
        // the name is a parameter / a rebinding / a lambda parameter / a comprehension variable
        "from functools import partial\nfrom itertools import starmap\nfrom collections import defaultdict\nclass R:\n    pass\ndef fn(*a):\n    return 0\ndef g(R):\n    return partial(R, 2)()\nprint(g(fn))\nal = R\nal = fn\nprint(partial(al, 2)())\nh = lambda R: list(starmap(R, [(1, 2)]))\nprint(h(fn))\nprint([defaultdict(t)['k'] for t in (int, list)])\n",
        // a class the module defines twice, a class decorated by something else, an instance without `__call__`
        "from functools import partial\nfrom collections import defaultdict\nclass R:\n    pass\nclass R:\n    pass\nprint(partial(R)())\ndef deco(c):\n    return lambda *a: 0\n@deco\nclass S:\n    pass\nprint(partial(S, 1)())\nclass U:\n    pass\nprint(defaultdict(U()))\n",
        // the entry name rebound, or a user function of the same name
        "def partial(f, *a):\n    return lambda: f(*a)\nclass R:\n    def __init__(self, x):\n        self.x = x\nprint(partial(R, 3)())\n",
        "import functools\nfunctools = None\nclass R:\n    pass\ndef f():\n    return 1\n",
        // a callable instance whose base cannot be seen
        "from itertools import accumulate\nimport json\nclass T(json.JSONEncoder):\n    def __call__(self, *a):\n        return 0\nprint(list(accumulate([1], T())))\n",
    ];

    fn callable_keys(src: &str) -> Vec<String> {
        errors(src)
            .into_iter()
            .filter(|e| e.starts_with("callable-arg:"))
            .collect()
    }

    #[test]
    fn test_refuse1_callable_witnesses_are_refused() {
        for (key, src) in CALLABLE_WITNESSES {
            assert!(
                refused_with(src, key),
                "{key} not refused:\n{src}\n{:?}",
                errors(src)
            );
        }
    }

    #[test]
    fn test_refuse1_callable_controls_compile() {
        for src in CALLABLE_CONTROLS {
            let got = callable_keys(src);
            assert!(got.is_empty(), "control refused:\n{src}\n{got:?}");
        }
    }

    /// The direct call of a partial and its alias are refused once each, not once per call.
    #[test]
    fn test_refuse1_one_diagnostic_per_partial() {
        let src = "from functools import partial\nclass R:\n    def __init__(self, x):\n        self.x = x\np = partial(R, 3)\nprint(p().x, p().x, partial(R, 1)().x)\n";
        assert_eq!(callable_keys(src).len(), 2, "{:?}", errors(src));
    }

    /// Paired control of the CONTROLS: the refusal widened to functions refuses an ordinary `partial(fn, 3)`.
    #[test]
    fn control_refuse1_widened_to_functions_is_red() {
        let ordinary = CALLABLE_CONTROLS[0];
        assert!(callable_keys(ordinary).is_empty());
        crate::test_faults::set_thread(Some("refuse1_widen_functions"));
        let got = callable_keys(ordinary);
        crate::test_faults::set_thread(None);
        assert!(
            got.iter().any(|e| e.starts_with(KEY_CALLABLE_CLASS)),
            "widening the refusal to functions must refuse the ordinary row: {got:?}"
        );
    }

    /// Paired control of the WITNESSES: each row dropped, none of its witnesses is refused with its key.
    #[test]
    fn control_refuse1_drop_rows_is_red() {
        for (key, src) in CALLABLE_WITNESSES {
            let row = REFUSED_FORMS.iter().find(|r| r.key == *key).unwrap();
            crate::test_faults::set_thread(Some(row.drop_fault));
            let still = refused_with(src, key);
            crate::test_faults::set_thread(None);
            assert!(
                !still,
                "dropping {key} must let this witness compile:\n{src}"
            );
        }
    }

    /// What the run-time message of #763 / #771 must carry from each row: the key, then its rewrite.
    fn runtime_binding_gaps(runtime_src: &str) -> Vec<String> {
        let mut gaps = Vec::new();
        for key in [KEY_CALLABLE_CLASS, KEY_CALLABLE_INSTANCE] {
            let row = REFUSED_FORMS.iter().find(|r| r.key == key).unwrap();
            let start = format!("`{key}: ");
            let alt = row.alternative.replace('`', "\\`");
            let Some(at) = runtime_src.find(&start) else {
                gaps.push(format!("{key}: no run-time message"));
                continue;
            };
            let line = runtime_src[at..].lines().next().unwrap_or("");
            if !line.contains(&alt) {
                gaps.push(format!(
                    "{key}: the run-time message does not give the rewrite `{alt}`"
                ));
            }
        }
        gaps
    }

    /// The run-time message (the one helper the four entry points throw) is bound to the table's rows.
    #[test]
    fn test_refuse1_runtime_message_carries_the_key() {
        let src = include_str!("../../../runtime/src/runtime.js");
        assert_eq!(runtime_binding_gaps(src), Vec::<String>::new());
    }

    /// Paired control: a runtime whose message lost the key, or the rewrite, is RED.
    #[test]
    fn control_refuse1_runtime_message_mutants_are_red() {
        let src = include_str!("../../../runtime/src/runtime.js");
        let no_key = src.replace("`callable-arg:class: ", "`callable-arg:klass: ");
        assert!(!runtime_binding_gaps(&no_key).is_empty());
        let no_alt = src.replace("lambda *a: t(*a)", "lambda: t");
        assert!(!runtime_binding_gaps(&no_alt).is_empty());
    }

    /// The look-alike forms that stay admitted: none is refused with any key of the table.
    const CONTROLS: &[&str] = &[
        "from dataclasses import dataclass, field\n@dataclass\nclass H:\n    a: int\n    b: int = field(init=False, default=4)\n    c: list = field(init=False, default_factory=list)\nprint(H(1))\n",
        "class R:\n    def close(self):\n        pass\n    def __exit__(self, *a):\n        return False\n",
        "from dataclasses import dataclass\n@dataclass\nclass D:\n    x: int\n    @classmethod\n    def make(cls, x):\n        return cls(-x)\nprint(D.make(3))\n",
        "from dataclasses import dataclass\n@dataclass\nclass A:\n    x: int\nclass B(A):\n    def __post_init__(self):\n        self.x = 1\nprint(B(4).x)\n",
        "class C:\n    def __init__(self):\n        self._v = 0\n    @property\n    def v(self):\n        return self._v\n    @v.setter\n    def v(self, value):\n        self._v = value\n    @v.deleter\n    def v(self):\n        pass\n",
        "class B:\n    @property\n    def f(self):\n        return 1\nclass D(B):\n    def f(self):\n        return 2\nclass E(B):\n    f = 3\n",
        "class A:\n    pass\nclass B:\n    @property\n    def f(self):\n        return 1\nclass D(A, B):\n    @staticmethod\n    def f():\n        return 2\n",
        "class B:\n    @property\n    def f(self):\n        return 1\nclass M(B):\n    def f(self):\n        return 3\nclass D(M):\n    @staticmethod\n    def f():\n        return 2\n",
        "class C:\n    def get(self):\n        return 5\nC.get = lambda self: 7\nC.count = 3\nc = C()\ndef seven():\n    return 7\nc.get = seven\n",
        "import asyncio\nasync def main():\n    await asyncio.sleep(0)\n    return await asyncio.gather(asyncio.ensure_future(main2()))\nasync def main2():\n    return 1\nprint(asyncio.run(main()))\n",
        "import asyncio\ndef f(asyncio):\n    return asyncio.Event\n",
        "class K:\n    pass\nclass U:\n    def m(self):\n        import json as K\n        return K.dumps(1)\nclass k:\n    pass\ndef f():\n    import json as m\n    k = 3\n    return m.dumps(k)\n",
        "def f():\n    import json as k\n    return k.dumps(1)\nclass k:\n    pass\n",
        "class dumps:\n    pass\nfrom json import dumps\nprint(dumps(9))\n",
    ];

    #[test]
    fn test_refused_forms_every_row_has_a_witness() {
        for row in REFUSED_FORMS {
            assert!(
                WITNESSES.iter().any(|(k, _)| *k == row.key),
                "row {} has no witness",
                row.key
            );
            assert!(
                crate::test_faults::FAULTS.contains(&row.drop_fault),
                "row {}'s control {} is not a registered fault",
                row.key,
                row.drop_fault
            );
        }
    }

    #[test]
    fn test_refused_forms_witnesses_are_refused_with_their_key() {
        for (key, src) in WITNESSES {
            assert!(
                refused_with(src, key),
                "{key} not refused:\n{src}\n{:?}",
                errors(src)
            );
        }
    }

    #[test]
    fn test_refused_forms_controls_compile() {
        for src in CONTROLS {
            let errs = errors(src);
            assert!(
                !errs
                    .iter()
                    .any(|e| REFUSED_FORMS.iter().any(|r| e.starts_with(r.key))),
                "control refused:\n{src}\n{errs:?}"
            );
        }
    }

    /// The paired control of every row: with the row dropped, its witness compiles (no error with its key).
    #[test]
    fn control_refused_forms_drop_row_is_red() {
        for (key, src) in WITNESSES {
            let row = REFUSED_FORMS.iter().find(|r| r.key == *key).unwrap();
            crate::test_faults::set_thread(Some(row.drop_fault));
            let still = refused_with(src, key);
            crate::test_faults::set_thread(None);
            assert!(!still, "dropping {key} must let its witness compile");
        }
    }

    #[test]
    fn test_refused_forms_asyncio_exports_are_the_shipped_files() {
        let mut got: Vec<&str> = asyncio_exports().iter().map(String::as_str).collect();
        got.sort();
        assert_eq!(
            got,
            [
                "ensure_future",
                "gather",
                "gather_settled",
                "run",
                "sleep",
                "wait_first"
            ]
        );
    }

    /// A planted refused form in a larger program fails with its key, wherever it sits.
    #[test]
    fn test_refused_forms_planted_in_fixture() {
        let fixture = "import json\n\ndef helper(x):\n    return x * 2\n\nclass Outer:\n    class Inner:\n        def __del__(self):\n            pass\n\nprint(helper(2), json.dumps([1]))\n";
        assert!(
            refused_with(fixture, KEY_FINALIZER),
            "{:?}",
            errors(fixture)
        );
    }
}
