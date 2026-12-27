//! A.11 batch 1 — the v0.2.10 BOUNDARY REFUSALS (`plans/A11_ZERO_DIVERGE_PLAN.md` §2.3 B1–B4;
//! B5 `builtin-iterator-as-value` and R24 `unseedable-random` were LIFTED by 609a, see
//! `plans/PLAN_609a.md`). Every class is a LOUD compile-time refusal until its lift, tracked as
//! pythscribe #609.
//!
//! THE ONE AUTHORITY: a read-only AST pre-pass run at the top of `emit_module` — the single seam
//! every codegen entry point passes through (the #491 `captured_global_rename` precedent) — whose
//! findings `emit_module` surfaces through `emit_import_error`, so `pyths compile` / `check` /
//! `run` / `test` / `bundle` FAIL (non-zero exit, an `error: …` line naming the construct, the
//! boundary class, the version and the issue) instead of shipping a silent divergence or a
//! run-time throw after output. No emission site learns anything; a construct is refused in one
//! place or not at all.
//!
//! NARROWNESS CONTRACT (plan §2.3 "Collateral = 0"; the build-time measurement is the five
//! corpora under `tests/conformance/harness.py` plus every `.ps` source in the repo): each rule
//! refuses EXACTLY the construct named here and nothing a currently-matching program uses.
//!
//! - B1 `boundary:bytes-method` — a method call whose receiver is STATICALLY bytes / bytearray
//!   (a `b'…'` literal, `bytes(...)`, `bytearray(...)` with the builtin name unshadowed) and
//!   whose method has a `__PY_SIGS` row but no `PyBytes` / `PyByteArray` implementation. Since
//!   609a every row is implemented (CPython-exact), so `BYTES_REFUSED` is EMPTY and the rule
//!   refuses nothing; it stays the one place a future unimplemented row is refused, bound to the
//!   runtime by `bytes_refused_set_is_exactly_the_runtime_gap` (such a row turns that test RED
//!   until it is implemented or listed here).
//! - B2 (`boundary:builtin-subclass`) is RETIRED (609c M2, spec 15-10-26-lib-builtin-subclass
//!   I9): every builtin base is admitted; what stays refused is CPython's own refusal (`bool`,
//!   `NoneType`, `range`, … and the layout conflicts), raised at class creation by the runtime's
//!   solid-base authority.
//! - B3 `boundary:object-model-dunder` — (a) a class body defining one of `DUNDER_DEFS`; (b) a
//!   read OR write of one of `DUNDER_ATTRS`, or a store / `del` of `.__class__` (`__mro__` and
//!   `__bases__` are NOT in the set: both are implemented and read by currently-passing programs
//!   and tests); (c) `super(...)` in any position other than the base of a LOAD attribute —
//!   `super().m()` / `super().x` / `super(C, self).m()` stay admitted; `str(super())`,
//!   `super().x = 1`, `del super().x`, a bare `super(str, 0)` are refused.
//! - B4 `coroutine-as-value` — LIFTED by 609b (`plans/PLAN_609b.md`): no longer a refusal but
//!   THE ONE SWITCH of coroutine PROTOCOL MODE. A module with the evidence below compiles every
//!   plain coroutine function (`is_protocol_coroutine`) to a CPython coroutine object (runtime.js
//!   `PyCoroutine`: lazy, `send` / `throw` / `close`, `await` = `yield from __await__()`); a
//!   module without it is emitted exactly as before (a JS `async function`, eager to its first
//!   `await`). The only residual refusal of the class, in a protocol-mode module, is an `await` /
//!   `async for` inside a comprehension or generator expression of a coroutine function (the
//!   comprehension frame cannot host the generator delegation) — `COMP_AWAIT_CONSTRUCT`.
//!   The evidence (unchanged from the v0.2.10 refusal): an un-awaited call of an `async def`-bound
//!   name whose coroutine object FLOWS INTO a receiver of the coroutine protocol
//!   (`COROUTINE_DRIVERS`: `.send(` / `.throw(` / `.close(`). The flow is a name-level,
//!   module-wide dataflow over the same pre-pass (review r1 B-1): a protocol call is EVIDENCE only
//!   when its receiver is (a) the un-awaited async-def call itself (`foo().send(None)`), (b) a name
//!   bound from one (`coro = foo(); coro.send(None)`), or (c) a parameter of a function that is
//!   passed one (`run_coro(coro0())` where `run_coro` does `c.send(None)`); an AWAITED protocol
//!   call (`await ws.send(m)`) is never evidence, because `coroutine.send` is synchronous. Only the
//!   async-def calls that reach an evidenced receiver are evidence, so `.send` / `.close` on a
//!   socket, WebSocket, channel, queue or file, `asyncio.gather(*[f(c) for c in cs])`,
//!   `tasks = [f(i) for i in …]`, `async for x in agen()`, `c = work(); await c` and the
//!   fire-and-forget `use_effect(lambda: load())` leave a module in the JS form (its eager-start
//!   deviation is recorded in `backlog_v0.2.11.md`). The name-level approximation is
//!   module-wide: a name bound to a coroutine in one scope and `.close()`d as a file in another
//!   collides (over-detection: the module gets CPython's lazy semantics, harmless); a coroutine
//!   driven through a closure or a container is not seen (under-detection: the JS form's Promise
//!   has no `.send`, a LOUD AttributeError naming the construct).
//! - B5 / R24 (LIFTED, 609a): `type(x) == enumerate` & co. now hold by identity (the builtin
//!   iterator objects, runtime.js `__PyIterBase`) and `random.seed(n)` / `random.Random(n)`
//!   reproduce CPython's MT19937 streams (`stdlib/random.js`); neither is refused any more.
//!
//! Shadowing rule (uniform): a builtin name the module binds anywhere (assignment, def, class,
//! param, import, `global`, comprehension / match / except / with target) is the USER's name,
//! so B1 / B2 / B3(c) do not fire on it — a refusal only ever narrows on a user binding.
//!
//! Controls: the unit tests below (one refused SPOT + one admitted near-miss twin per class, the
//! runtime binding of `BYTES_REFUSED`, the `emit_module` seam), the pytest SPOTs in
//! `tests/pythscribe/test_boundary_refusals_a11.py` (the shipped binary, twins matched against
//! CPython), and the harness `--mutant bclass:/bmisuse:` runs recorded in the batch report.

use pyths_syntax::ast::*;
use pyths_syntax::walk::{
    for_each_child_body, for_each_child_expr, for_each_same_block_child, for_each_stmt_expr,
};
use std::collections::{HashMap, HashSet};

/// The pointer every lifted refusal carries (the stdlib coverage policy).
pub const LIFT: &str = "see the coverage policy in docs/known-limitations.md";

pub const CLASS_BYTES_METHOD: &str = "bytes-method";
pub const CLASS_OBJECT_MODEL_DUNDER: &str = "object-model-dunder";
pub const CLASS_COROUTINE_AS_VALUE: &str = "coroutine-as-value";
/// a static `T.attr` read on an unshadowed builtin type, off the inclusion table (axis T).
pub const CLASS_LINC_TYPE_ATTR: &str = "inclusion-table";
/// B6 `exception-group`: PEP 654 has no runtime (no `BaseExceptionGroup` / `ExceptionGroup`
/// class, no `except*` matching). An `except*` handler, and any read of the two builtin names
/// the module does not bind, are refused; a program that never names them is untouched.
pub const CLASS_EXCEPTION_GROUP: &str = "exception-group";
/// B6: the builtin exception-group class names (CPython 3.14 `builtins`).
pub const EXCEPTION_GROUP_NAMES: &[&str] = &["BaseExceptionGroup", "ExceptionGroup"];

/// The builtin type names a class may list as a base (609c: every one; `bool` is CPython's own
/// refusal, raised at class creation). A class with such a base (directly, or through a class of
/// the module that has one) may define `__new__` (I3: the immutable base's `__new__` decides the
/// value).
pub const BUILTIN_BASES: &[&str] = &[
    "list",
    "tuple",
    "dict",
    "str",
    "int",
    "float",
    "set",
    "frozenset",
    "bytes",
    "bytearray",
    "complex",
    "bool",
];

/// B3(a): the object-model dunders a class body may not define.
pub const DUNDER_DEFS: &[&str] = &[
    "__new__",
    "__setattr__",
    "__delattr__",
    "__getattribute__",
    "__set_name__",
    "__init_subclass__",
    "__class_getitem__",
    "__get__",
    "__set__",
    "__delete__",
];

/// B3(b): the introspection attributes that may not be read or written.
pub const DUNDER_ATTRS: &[&str] = &[
    "__dict__",
    "__code__",
    "__defaults__",
    "func_defaults",
    "__kwdefaults__",
    "__annotations__",
    "__closure__",
    "__globals__",
];

/// B4: the coroutine-protocol methods (plan §2.3); a NON-awaited call of one on an evidenced
/// receiver is the drive. `coroutine.send` is synchronous, so `await x.send(...)` is a transport
/// (`WebSocket.send`), never the protocol.
pub const COROUTINE_DRIVERS: &[&str] = &["send", "throw", "close"];

/// B1: the bytes / bytearray methods with a `__PY_SIGS` row and NO class implementation
/// (`__pyBytesMethCall` → `NotImplementedError` at run time). EMPTY since 609a: every row has a
/// CPython-exact `PyBytes` / `PyByteArray` implementation. The table and the rule stay as the ONE
/// place a future row without an implementation is refused: `bytes_refused_set_is_exactly_the_
/// runtime_gap` binds the table to the runtime sources, so such a row turns that test RED until it
/// is listed here (and therefore refused at compile time) or implemented.
pub const BYTES_REFUSED: &[&str] = &[];

/// B1: the bytearray-only rows without a class implementation (EMPTY since 609a: `resize`).
pub const BYTEARRAY_REFUSED_EXTRA: &[&str] = &[];

/// B4 residual (609b): the construct a protocol-mode coroutine function may not contain.
pub const COMP_AWAIT_CONSTRUCT: &str =
    "an `await` / `async for` inside a comprehension or generator expression";

/// 609b: is this `def` a plain COROUTINE FUNCTION — the kind protocol mode compiles to a CPython
/// coroutine object? `async def` without `yield` (an async generator is not a coroutine), and not
/// a codegen-consumed / accessor decorator (`@component` / `@psx` / `@handler` keep the JS calling
/// convention; a property accessor cannot be a generator). The emitter and this pre-pass share it.
pub fn is_protocol_coroutine(is_async: bool, body: &[Stmt], decorators: &[Expr]) -> bool {
    is_async
        && !crate::emit::body_contains_yield(body)
        && !decorators.iter().any(|d| match &d.kind {
            ExprKind::Name(n) => {
                matches!(n.as_str(), "component" | "psx" | "handler" | "property")
            }
            ExprKind::Attribute { attr, .. } => {
                matches!(attr.as_str(), "setter" | "deleter" | "getter")
            }
            _ => false,
        })
}

/// The pre-pass result: the refusals, and whether the module runs in coroutine PROTOCOL MODE.
#[derive(Debug, Clone, Default)]
pub struct BoundaryReport {
    pub refusals: Vec<Refusal>,
    pub coroutine_protocol: bool,
}

/// One refusal: its boundary class (without the `boundary:` prefix) and the diagnostic.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refusal {
    pub class: &'static str,
    pub message: String,
}

/// The ONE diagnostic shape: the construct, the version, the registered boundary class, the
/// lift. `boundary:<class>` appears verbatim so a corpus TRIAGE row and a test can key on it.
pub fn refusal_message(class: &str, construct: &str) -> String {
    if class == CLASS_EXCEPTION_GROUP {
        return format!(
            "{construct} is not supported in PythScribe v0.2.10 (boundary:{class}; exception \
             groups have no runtime)"
        );
    }
    format!("{construct} is not supported in PythScribe v0.2.10 (boundary:{class}; {LIFT})")
}

/// Run the pre-pass over `module`: every refused construct, de-duplicated, in source order.
pub fn check_boundaries(module: &Module) -> Vec<Refusal> {
    boundary_report(module).refusals
}

/// THE pre-pass: the refusals plus the 609b protocol-mode switch (B4 evidence anywhere in the
/// module). In protocol mode a coroutine function whose body awaits inside a comprehension is the
/// residual refusal (`COMP_AWAIT_CONSTRUCT`).
pub fn boundary_report(module: &Module) -> BoundaryReport {
    let mut w = Walker::default();
    w.collect(&module.body);
    w.resolve();
    w.check_body(&module.body);
    // B6: a read of an exception-group name that CPython resolves to the builtin (scope-exact: a
    // binding in another function does not make a module-level read the user's)
    // (the read is a builtin name the inclusion table refuses: the diagnostic leads with THAT name's key, so the
    // two refusals of one read carry one key -- the admission authority's)
    for n in exception_group_builtin_reads(&module.body) {
        w.refuse(
            CLASS_EXCEPTION_GROUP,
            &format!(
                "{}: the builtin exception-group class `{n}`",
                crate::linc::key("B", "builtins", n)
            ),
        );
    }
    // sweep2c (#631): a module-namespace binding of a builtin name the inclusion table refuses makes
    // every module-level read of it order-dependent (the builtin until the binding runs): refused at
    // compile time with the read refusal's key
    for n in refused_builtin_module_bindings(&module.body) {
        let class = if EXCEPTION_GROUP_NAMES.contains(&n) {
            CLASS_EXCEPTION_GROUP
        } else {
            CLASS_LINC_TYPE_ATTR
        };
        w.refuse(
            class,
            &format!(
                "{}: a binding of the builtin name `{n}` in the module namespace (CPython's reads of \
                 a module-level name see the builtin until the binding has run, an order the compiled \
                 module cannot follow; bind it inside a function, or use another name)",
                crate::linc::key("B", "builtins", n)
            ),
        );
    }
    // #637 round 2: the decimal operations the runtime does not port, on a STATICALLY known `decimal.Decimal`
    // receiver (`decimal_refusal.rs`, its own binding pre-pass), refused at this same seam
    for message in crate::decimal_refusal::check_decimal(module) {
        if w.seen.insert(message.clone()) {
            w.out.push(Refusal {
                class: crate::decimal_refusal::CLASS_DECIMAL_UNPORTED,
                message,
            });
        }
    }
    // brand1 (#665): a spelling of a runtime property name (`brand_names.rs`), refused at this same seam
    for message in crate::brand_names::check(module) {
        if w.seen.insert(message.clone()) {
            w.out.push(Refusal {
                class: crate::brand_names::CLASS_BRAND,
                message,
            });
        }
    }
    let coroutine_protocol = w.protocol;
    if coroutine_protocol {
        let coros = std::mem::take(&mut w.coro_defs);
        for (f, body) in coros {
            if body_awaits_in_comprehension(body) {
                w.refuse(
                    CLASS_COROUTINE_AS_VALUE,
                    &format!(
                        "`async def {f}`: {COMP_AWAIT_CONSTRUCT} of a coroutine function in a \
                         module that drives coroutines with `.send()` / `.throw()` / `.close()`"
                    ),
                );
            }
        }
    }
    BoundaryReport {
        refusals: w.out,
        coroutine_protocol,
    }
}

/// B6: the scopes of CPython's name resolution (LEGB), for the two exception-group names only.
#[derive(Clone, Copy, PartialEq, Eq)]
enum ScopeKind {
    Module,
    Function,
    Class,
}

struct Scope<'a> {
    kind: ScopeKind,
    /// the names this scope binds (its locals)
    bound: HashSet<&'a str>,
    /// `global` declarations of this scope (a read of one resolves at module scope)
    globals: HashSet<&'a str>,
}

/// The names a scope's own body binds: every binding statement and walrus target of the body,
/// not of a nested def / class / lambda / comprehension body (their own scopes); a nested def or
/// class binds its NAME here. `global` names are recorded apart.
fn scope_binders<'a>(
    body: &'a [Stmt],
    bound: &mut HashSet<&'a str>,
    globals: &mut HashSet<&'a str>,
) {
    scope_binders_raw(body, bound, globals);
    // a `global` name is the module's, never this scope's local
    for g in globals.iter() {
        bound.remove(g);
    }
}

/// `scope_binders` before the `global` names are taken out: every name the scope's own code
/// makes LOCAL to it (`symtable.c` DEF_LOCAL), including the stores a `global` declaration sends to
/// the module (`symtable.c`: DEF_GLOBAL together with a binding use compiles to STORE_GLOBAL). An
/// annotation without a value counts here: it makes the name local to a function block.
fn scope_binders_raw<'a>(
    body: &'a [Stmt],
    bound: &mut HashSet<&'a str>,
    globals: &mut HashSet<&'a str>,
) {
    scope_names_raw(body, bound, globals, true)
}

/// The names a block's own code STORES (THE census collector): `scope_binders_raw` without the
/// annotations that have no value. `symtable.c:symtable_visit_stmt` gives `N: T` DEF_LOCAL, but
/// `codegen.c:codegen_annassign` emits a store only for a value, so `N: T` leaves the module (or
/// class) namespace without N and every `LOAD_NAME` / `LOAD_GLOBAL` of N still reaches the builtin.
fn scope_stores_raw<'a>(
    body: &'a [Stmt],
    bound: &mut HashSet<&'a str>,
    globals: &mut HashSet<&'a str>,
) {
    let annotations_bind = crate::test_faults::is_active("n631_bare_annotation_binds");
    scope_names_raw(body, bound, globals, annotations_bind)
}

/// One walk for both collectors: `annotations_bind` is whether `N: T` (no value) counts.
fn scope_names_raw<'a>(
    body: &'a [Stmt],
    bound: &mut HashSet<&'a str>,
    globals: &mut HashSet<&'a str>,
    annotations_bind: bool,
) {
    for s in body {
        match &s.kind {
            StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
                bound.insert(name.as_str());
            }
            StmtKind::Assign { targets, .. } => targets.iter().for_each(|t| binder_names(t, bound)),
            StmtKind::AnnAssign { target, value, .. } => {
                if value.is_some() || annotations_bind {
                    binder_names(target, bound)
                }
            }
            StmtKind::AugAssign { target, .. } => binder_names(target, bound),
            StmtKind::For { target, .. } => {
                if !crate::test_faults::is_active("n631_census_skips_for") {
                    binder_names(target, bound)
                }
            }
            StmtKind::Del(targets) => targets.iter().for_each(|t| binder_names(t, bound)),
            StmtKind::With { items, .. } => {
                for it in items {
                    if let Some(v) = &it.optional_var {
                        binder_names(v, bound);
                    }
                }
            }
            StmtKind::Import { names } => {
                for a in names {
                    bound.insert(
                        a.alias
                            .as_deref()
                            .unwrap_or_else(|| a.name.split('.').next().unwrap_or(&a.name)),
                    );
                }
            }
            StmtKind::ImportFrom { names, .. } => {
                for a in names.iter().filter(|a| a.name != "*") {
                    bound.insert(a.alias.as_deref().unwrap_or(&a.name));
                }
            }
            StmtKind::Try { handlers, .. } => {
                for h in handlers {
                    if let Some(n) = &h.name {
                        bound.insert(n.as_str());
                    }
                }
            }
            StmtKind::Global(names) => names.iter().for_each(|n| {
                globals.insert(n.as_str());
            }),
            StmtKind::Match { cases, .. } => {
                for c in cases {
                    pattern_binders(&c.pattern, bound);
                }
            }
            _ => {}
        }
        for_each_stmt_expr(s, &mut |e| block_walrus_binders(e, bound));
        // (walk.rs never yields a def / class body here: those are their own scopes)
        for_each_child_body(s, &mut |b| {
            scope_names_raw(b, bound, globals, annotations_bind)
        });
    }
}

/// The walrus targets an expression stores into the block that evaluates it (`symtable.c`:
/// `NamedExpr` -> `DEF_LOCAL` of the current block, a comprehension's walrus extended to the
/// enclosing block), recursing through THE same-block walker (`for_each_same_block_child`: a
/// lambda's defaults are this block's, its body is not).
fn block_walrus_binders<'a>(e: &'a Expr, bound: &mut HashSet<&'a str>) {
    if let ExprKind::NamedExpr { target, .. } = &e.kind {
        binder_names(target, bound);
    }
    if crate::test_faults::is_active("n631_lambda_defaults_skipped")
        && matches!(e.kind, ExprKind::Lambda { .. })
    {
        return;
    }
    for_each_same_block_child(e, &mut |c| block_walrus_binders(c, bound));
}

/// B6: every read of `BaseExceptionGroup` / `ExceptionGroup` that CPython resolves to the
/// BUILTIN: no binding in the reading scope, in an enclosing function scope (class scopes are
/// skipped, as CPython skips them for nested code), or at module level (a `global` declaration
/// anywhere counts as a module binding). In source order, de-duplicated by the caller.
fn exception_group_builtin_reads(body: &[Stmt]) -> Vec<&str> {
    let module = module_namespace_scope(body);
    let mut out = Vec::new();
    let mut stack = vec![module];
    eg_body(body, &mut stack, &mut out);
    out
}

/// sweep2c (#631): every binding of a builtin name the inclusion table refuses as a VALUE
/// (`linc::builtin_refused`, no runtime value) that lands in the MODULE namespace: a module-block
/// binding of any form at any compound-statement depth, or a store under `global` in a def / class
/// at any depth (THE census of `module_namespace_scope`). A module-namespace name is read through
/// `LOAD_NAME` / `LOAD_GLOBAL`, which fall back to the builtin while the binding has not run
/// (`symtable.c:analyze_name`, `bytecodes.c` LOAD_NAME / LOAD_GLOBAL), so every read's answer
/// depends on run-time order: refused at compile time. A function-local, `nonlocal`, parameter or
/// comprehension-target binding is LOCAL / FREE in every block that reads it (never the builtin)
/// and a class-body binding is read in straight-line order (owner position 3): not refused here.
/// Sorted by name (deterministic diagnostics).
pub fn refused_builtin_module_bindings(body: &[Stmt]) -> Vec<&str> {
    if crate::test_faults::is_active("n631_module_rebind_admitted") {
        return Vec::new();
    }
    let module = module_namespace_scope(body);
    let mut out: Vec<&str> = module
        .bound
        .into_iter()
        .filter(|n| crate::linc::builtin_refused(n))
        .collect();
    out.sort_unstable();
    out
}

/// The names a module binds in its own namespace on ANY path (THE census below, owned strings):
/// the star-visibility pre-pass (`relstar.rs`, #588) reads it to find the module-level binders a
/// static export list cannot publish.
pub fn module_namespace_binders(body: &[Stmt]) -> HashSet<String> {
    module_namespace_scope(body)
        .bound
        .into_iter()
        .map(str::to_string)
        .collect()
}

/// The names a module DELETES from its own namespace on ANY path (THE census below, with its per-block
/// collector narrowed to `del` targets): a module-block `del` at any compound-statement depth
/// (`DELETE_NAME` on the module dict), and a `del` of a name the deleting def / class declares
/// `global` (`DELETE_GLOBAL`). A def's, class body's or method's own `del` (`DELETE_FAST` /
/// `DELETE_NAME` on the class namespace) and a `nonlocal` one (`DELETE_DEREF`) never touch the
/// module (`symtable.c:analyze_name`, `codegen.c:codegen_nameop`). The star-visibility pre-pass
/// (`relstar.rs`, #588) reads it: a deleted module name is star-exported only while it is bound.
pub fn module_namespace_deletions(body: &[Stmt]) -> HashSet<String> {
    module_namespace_census(body, scope_deletes_raw)
        .bound
        .into_iter()
        .map(str::to_string)
        .collect()
}

/// land2b (#588): the names some read in the module may observe as the binding the relative star at
/// top-level position `star` gives (`ceval.c:import_all_from` copies the target's names when the
/// star runs). A read is resolved as `symtable.c:analyze_name` / `analyze_block` do: a function,
/// lambda or comprehension block's own binding (parameter, local, comprehension target) or an
/// enclosing function's binding (FREE) is never the star's; a class block is invisible to nested
/// code. A read that reaches the module namespace (`LOAD_NAME` / `LOAD_GLOBAL`), or a class block's
/// `LOAD_NAME` of its own name, observes the star unless the block has bound the name on EVERY path
/// between the star and the read (a store on every branch that falls through, the target of the
/// enclosing `for` / `with` / handler body). A module-namespace store or `del` after the star
/// replaces the star's binding for good; a class block's `del` uncovers the globals again. Module
/// code that runs before the star cannot observe it; code that runs later (a def / lambda body, a
/// generator expression) is judged at the point where its code object is made. A store under
/// `global` in a def counts for the def's own later reads, unless the def is a generator or a
/// coroutine (it can suspend across the star).
pub fn star_observing_reads(body: &[Stmt], star: usize) -> HashSet<String> {
    let mut w = StarReads {
        out: HashSet::new(),
        frames: vec![ReadFrame {
            kind: ScopeKind::Module,
            bound: HashSet::new(),
            globals: HashSet::new(),
            shadow: HashSet::new(),
            deferred: false,
            suspends: false,
            mod_past: false,
            mod_shadow: HashSet::new(),
        }],
    };
    for (i, s) in body.iter().enumerate() {
        if i == star {
            // the star (re)binds its names now: nothing stored before it shadows them
            w.frames[0].shadow.clear();
            w.frames[0].mod_past = true;
            continue;
        }
        w.stmt(s);
    }
    w.out
}

struct ReadFrame<'a> {
    kind: ScopeKind,
    /// function: its locals (parameters, binders, minus `global`); class: its stores (minus `global`)
    bound: HashSet<&'a str>,
    globals: HashSet<&'a str>,
    /// the names this block has stored on every path so far (module: since the star; class: its
    /// namespace; function: its `global` names)
    shadow: HashSet<&'a str>,
    /// the block's code runs later than the statement that makes it (a def / lambda / genexp body)
    deferred: bool,
    /// a generator / coroutine body: it can suspend across the star, so its own `global` stores
    /// never shadow it
    suspends: bool,
    /// the module's state when this block's code was made: past the star, and its shadow then
    /// (the module frame keeps its live state in `mod_past` / `shadow`)
    mod_past: bool,
    mod_shadow: HashSet<&'a str>,
}

struct StarReads<'a> {
    out: HashSet<String>,
    frames: Vec<ReadFrame<'a>>,
}

impl<'a> StarReads<'a> {
    fn push(&mut self, kind: ScopeKind, scope: Scope<'a>, deferred: bool) {
        let parent = self.frames.last().expect("module frame");
        let (mod_past, mod_shadow) = if self.frames.len() == 1 {
            (parent.mod_past, parent.shadow.clone())
        } else {
            (parent.mod_past, parent.mod_shadow.clone())
        };
        self.frames.push(ReadFrame {
            kind,
            bound: scope.bound,
            globals: scope.globals,
            shadow: HashSet::new(),
            deferred: deferred || parent.deferred,
            suspends: false,
            mod_past,
            mod_shadow,
        });
    }

    fn read(&mut self, n: &'a str) {
        if crate::test_faults::is_active("n588_star_read_scope_blind") {
            // the land2 census: every read of the name, in any block, at any position
            self.out.insert(n.to_string());
            return;
        }
        let inner = self.frames.len() - 1;
        for i in (1..=inner).rev() {
            let f = &self.frames[i];
            if f.kind == ScopeKind::Class && i != inner {
                continue;
            }
            if f.globals.contains(n) {
                if f.shadow.contains(n) {
                    return;
                }
                break;
            }
            if f.bound.contains(n) {
                if f.kind == ScopeKind::Function {
                    return;
                }
                // a class block's LOAD_NAME: the class dict once the binding ran, else the globals
                if f.shadow.contains(n) {
                    return;
                }
                break;
            }
        }
        let f = &self.frames[inner];
        let (past, shadow) = if inner == 0 {
            (f.mod_past, &f.shadow)
        } else {
            (f.mod_past, &f.mod_shadow)
        };
        let observes = if past {
            !shadow.contains(n)
        } else {
            f.deferred
        };
        if observes {
            self.out.insert(n.to_string());
        }
    }

    /// A name store in the innermost block: it shadows the star only where the block's own name
    /// is the one the star could reach (module: every name; class: its namespace; function: a
    /// `global` name).
    fn store(&mut self, n: &'a str) {
        let f = self.frames.last_mut().expect("frame");
        let counts = match f.kind {
            ScopeKind::Module => true,
            ScopeKind::Class => !f.globals.contains(n),
            ScopeKind::Function => f.globals.contains(n) && !f.suspends,
        };
        if counts {
            f.shadow.insert(n);
        }
    }

    fn store_target(&mut self, t: &'a Expr) {
        let mut names = HashSet::new();
        binder_names(t, &mut names);
        for n in names {
            self.store(n);
        }
    }

    fn shadow(&self) -> HashSet<&'a str> {
        self.frames.last().expect("frame").shadow.clone()
    }

    fn set_shadow(&mut self, s: HashSet<&'a str>) {
        self.frames.last_mut().expect("frame").shadow = s;
    }

    /// Walk `body` from shadow `start`; returns the shadow at its end, or `None` when the block
    /// never falls through (it ends in `return` / `raise` / `break` / `continue`).
    fn branch(&mut self, body: &'a [Stmt], start: &HashSet<&'a str>) -> Option<HashSet<&'a str>> {
        self.set_shadow(start.clone());
        self.block(body);
        let exits = body.last().is_some_and(|s| {
            matches!(
                s.kind,
                StmtKind::Return(_) | StmtKind::Raise(..) | StmtKind::Break | StmtKind::Continue
            )
        });
        (!exits).then(|| self.shadow())
    }

    /// The shadow after a statement whose falling-through ends are `ends` (none: unreachable).
    fn join(&mut self, start: HashSet<&'a str>, ends: Vec<Option<HashSet<&'a str>>>) {
        let mut ends = ends.into_iter().flatten();
        let after = match ends.next() {
            Some(first) => ends.fold(first, |mut acc, e| {
                acc.retain(|n| e.contains(n));
                acc
            }),
            None => start,
        };
        self.set_shadow(after);
    }

    fn block(&mut self, body: &'a [Stmt]) {
        for s in body {
            self.stmt(s);
        }
    }

    /// The reads of an assignment target: the receiver / index of an attribute or subscript store.
    fn target_reads(&mut self, t: &'a Expr) {
        match &t.kind {
            ExprKind::Name(_) => {}
            ExprKind::Tuple(elts) | ExprKind::List(elts) => {
                for e in elts {
                    self.target_reads(e);
                }
            }
            ExprKind::Starred(inner) => self.target_reads(inner),
            _ => {
                let mut kids: Vec<&'a Expr> = Vec::new();
                for_each_child_expr(t, &mut |c| kids.push(c));
                for c in kids {
                    self.expr(c);
                }
            }
        }
    }

    fn stmt(&mut self, s: &'a Stmt) {
        match &s.kind {
            StmtKind::Assign { targets, value } => {
                self.expr(value);
                for t in targets {
                    self.target_reads(t);
                }
                for t in targets {
                    self.store_target(t);
                }
            }
            StmtKind::AugAssign { target, value, .. } => {
                match &target.kind {
                    ExprKind::Name(n) => self.read(n),
                    _ => self.target_reads(target),
                }
                self.expr(value);
                self.store_target(target);
            }
            StmtKind::AnnAssign { target, value, .. } => {
                if let Some(v) = value {
                    self.expr(v);
                }
                if !matches!(target.kind, ExprKind::Name(_)) {
                    self.target_reads(target);
                } else if value.is_some() {
                    self.store_target(target);
                }
            }
            StmtKind::Del(targets) => {
                for t in targets {
                    match &t.kind {
                        ExprKind::Name(n) => {
                            self.read(n);
                            let f = self.frames.last_mut().expect("frame");
                            if f.kind == ScopeKind::Class && !f.globals.contains(n.as_str()) {
                                f.shadow.remove(n.as_str());
                            } else {
                                self.store(n);
                            }
                        }
                        _ => self.target_reads(t),
                    }
                }
            }
            StmtKind::FuncDef {
                name,
                params,
                body,
                is_async,
                ..
            } => {
                for_each_stmt_expr(s, &mut |e| self.expr(e));
                let sc = eg_new_scope(ScopeKind::Function, params, body);
                self.push(ScopeKind::Function, sc, true);
                let mut suspends = *is_async;
                pyths_syntax::walk::walk_body_exprs(body, &mut |e| {
                    suspends |= matches!(
                        e.kind,
                        ExprKind::Yield(_) | ExprKind::YieldFrom(_) | ExprKind::Await(_)
                    )
                });
                self.frames.last_mut().expect("frame").suspends = suspends;
                self.block(body);
                self.frames.pop();
                self.store(name);
            }
            StmtKind::ClassDef { name, body, .. } => {
                for_each_stmt_expr(s, &mut |e| self.expr(e));
                let sc = eg_new_scope(ScopeKind::Class, &[], body);
                self.push(ScopeKind::Class, sc, false);
                self.block(body);
                self.frames.pop();
                self.store(name);
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.expr(test);
                let start = self.shadow();
                let mut ends = vec![self.branch(body, &start)];
                for (t, b) in elif_clauses {
                    self.set_shadow(start.clone());
                    self.expr(t);
                    ends.push(self.branch(b, &start));
                }
                match else_body {
                    Some(b) => ends.push(self.branch(b, &start)),
                    None => ends.push(Some(start.clone())),
                }
                self.join(start, ends);
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                self.expr(test);
                let start = self.shadow();
                self.branch(body, &start);
                if let Some(b) = else_body {
                    self.branch(b, &start);
                }
                self.set_shadow(start);
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                self.expr(iter);
                self.target_reads(target);
                let start = self.shadow();
                self.store_target(target);
                let in_loop = self.shadow();
                self.branch(body, &in_loop);
                if let Some(b) = else_body {
                    self.branch(b, &start);
                }
                self.set_shadow(start);
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                let start = self.shadow();
                let body_end = self.branch(body, &start);
                let mut ends = Vec::new();
                for h in handlers {
                    self.set_shadow(start.clone());
                    if let Some(t) = &h.exc_type {
                        self.expr(t);
                    }
                    if let Some(n) = &h.name {
                        self.store(n);
                    }
                    let in_handler = self.shadow();
                    let mut end = self.branch(&h.body, &in_handler);
                    // a class block's handler name is unbound when the handler ends
                    if let (Some(n), Some(e)) = (&h.name, end.as_mut()) {
                        if self.frames.last().expect("frame").kind == ScopeKind::Class {
                            e.remove(n.as_str());
                        }
                    }
                    ends.push(end);
                }
                ends.push(match (else_body, body_end) {
                    (Some(b), Some(be)) => self.branch(b, &be),
                    (None, be) => be,
                    (Some(_), None) => None,
                });
                if let Some(b) = finally_body {
                    self.branch(b, &start);
                }
                self.join(start, ends);
            }
            StmtKind::With { items, body, .. } => {
                for it in items {
                    self.expr(&it.context_expr);
                    if let Some(v) = &it.optional_var {
                        self.target_reads(v);
                        self.store_target(v);
                    }
                }
                // the body may end early (an exception its context manager suppresses)
                let start = self.shadow();
                self.branch(body, &start);
                self.set_shadow(start);
            }
            StmtKind::Match { subject, cases } => {
                self.expr(subject);
                let start = self.shadow();
                for c in cases {
                    self.set_shadow(start.clone());
                    let mut pexprs: Vec<&'a Expr> = Vec::new();
                    pyths_syntax::walk::for_each_pattern_expr(&c.pattern, &mut |e| pexprs.push(e));
                    for e in pexprs {
                        self.expr(e);
                    }
                    if let Some(g) = &c.guard {
                        self.expr(g);
                    }
                    self.branch(&c.body, &start);
                }
                self.set_shadow(start);
            }
            StmtKind::Import { names } => {
                for a in names {
                    self.store(
                        a.alias
                            .as_deref()
                            .unwrap_or_else(|| a.name.split('.').next().unwrap_or(&a.name)),
                    );
                }
            }
            StmtKind::ImportFrom { names, .. } => {
                for a in names.iter().filter(|a| a.name != "*") {
                    self.store(a.alias.as_deref().unwrap_or(&a.name));
                }
            }
            StmtKind::Expr(_)
            | StmtKind::Return(_)
            | StmtKind::Raise(..)
            | StmtKind::Assert { .. } => {
                for_each_stmt_expr(s, &mut |e| self.expr(e));
            }
            StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass
            | StmtKind::ImportSideEffect(_)
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_) => {}
        }
    }

    fn expr(&mut self, e: &'a Expr) {
        match &e.kind {
            ExprKind::Name(n) => self.read(n),
            ExprKind::NamedExpr { target, value } => {
                self.expr(value);
                self.target_reads(target);
            }
            ExprKind::Lambda { params, body } => {
                for p in params {
                    if let Some(d) = &p.default {
                        self.expr(d);
                    }
                }
                let mut sc = eg_new_scope(ScopeKind::Function, params, &[]);
                block_walrus_binders(body, &mut sc.bound);
                self.push(ScopeKind::Function, sc, true);
                self.expr(body);
                self.frames.pop();
            }
            ExprKind::ListComp { generators, .. }
            | ExprKind::SetComp { generators, .. }
            | ExprKind::GeneratorExp { generators, .. }
            | ExprKind::DictComp { generators, .. } => {
                // the first iterable is evaluated in the enclosing block; a generator expression's
                // body runs when it is iterated
                let first = generators.first().map(|g| &g.iter);
                if let Some(g0) = first {
                    self.expr(g0);
                }
                let mut bound = HashSet::new();
                for g in generators {
                    binder_names(&g.target, &mut bound);
                }
                let sc = Scope {
                    kind: ScopeKind::Function,
                    bound,
                    globals: HashSet::new(),
                };
                let lazy = matches!(e.kind, ExprKind::GeneratorExp { .. });
                self.push(ScopeKind::Function, sc, lazy);
                let mut kids: Vec<&'a Expr> = Vec::new();
                for_each_child_expr(e, &mut |c| kids.push(c));
                for c in kids {
                    if first.is_some_and(|g0| std::ptr::eq(c, g0)) {
                        continue;
                    }
                    self.expr(c);
                }
                self.frames.pop();
            }
            _ => {
                let mut kids: Vec<&'a Expr> = Vec::new();
                for_each_child_expr(e, &mut |c| kids.push(c));
                for c in kids {
                    self.expr(c);
                }
            }
        }
    }
}

/// The `del` targets of one block (never entering a def / class body: their own blocks), with the
/// block's `global` declarations (`scope_binders_raw` narrowed to the Del context).
fn scope_deletes_raw<'a>(
    body: &'a [Stmt],
    deleted: &mut HashSet<&'a str>,
    globals: &mut HashSet<&'a str>,
) {
    for s in body {
        match &s.kind {
            StmtKind::Del(targets) => targets.iter().for_each(|t| binder_names(t, deleted)),
            StmtKind::Global(names) => names.iter().for_each(|n| {
                globals.insert(n.as_str());
            }),
            _ => {}
        }
        if crate::test_faults::is_active("n588_del_census_nested") {
            // the round-3 defect: a def / class body's own `del` counted as the module's
            if let StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } = &s.kind {
                scope_deletes_raw(body, deleted, globals);
            }
        }
        for_each_child_body(s, &mut |b| scope_deletes_raw(b, deleted, globals));
    }
}

/// THE module-namespace binding census (stores): see `module_namespace_census`. Its collector is
/// `scope_stores_raw` for the module block and for every `global`-declaring block alike: an
/// annotation without a value is not a store anywhere.
fn module_namespace_scope(body: &[Stmt]) -> Scope<'_> {
    module_namespace_census(body, scope_stores_raw)
}

/// One block's names of one kind (stores, or deletions), with the block's `global` declarations.
type BlockCollector = for<'a> fn(&'a [Stmt], &mut HashSet<&'a str>, &mut HashSet<&'a str>);

/// THE module-namespace census: the module block's own names of the collector's kind (with a
/// module-level `global` statement changing nothing) plus every `global`-declared name that the
/// declaring def / class also stores (or deletes), at any depth.
fn module_namespace_census(body: &[Stmt], collect: BlockCollector) -> Scope<'_> {
    let mut module = Scope {
        kind: ScopeKind::Module,
        bound: HashSet::new(),
        globals: HashSet::new(),
    };
    // At module level a `global` statement changes nothing (`symtable.c` analyze_name: a module-block
    // name is global with or without the declaration), so a store under it still binds the module:
    // the module's stores are collected WITHOUT taking the declared names out.
    collect(body, &mut module.bound, &mut module.globals);
    // A `global` declaration binds nothing by itself (`symtable.c` DEF_GLOBAL only redirects the
    // scope's uses of the name): the module binds a declared name only where the declaring scope
    // also STORES it (STORE_GLOBAL / DELETE_GLOBAL), at any depth. A declaration with no store
    // leaves every read of the name to reach the builtin.
    fn all_globals<'a>(body: &'a [Stmt], collect: BlockCollector, out: &mut HashSet<&'a str>) {
        for s in body {
            match &s.kind {
                StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } => {
                    let mut stored = HashSet::new();
                    let mut declared = HashSet::new();
                    collect(body, &mut stored, &mut declared);
                    if crate::test_faults::is_active("n631_global_decl_binds") {
                        out.extend(declared.iter().copied());
                    }
                    out.extend(declared.intersection(&stored).copied());
                    all_globals(body, collect, out)
                }
                _ => for_each_child_body(s, &mut |b| all_globals(b, collect, out)),
            }
        }
    }
    let mut g = HashSet::new();
    all_globals(body, collect, &mut g);
    module.bound.extend(g);
    module
}

/// Is a read of `n` in the innermost scope of `stack` refused at COMPILE time as the builtin? Only
/// where it reaches the builtin both as declared and as the bare read (every `global` declaration
/// ignored): a read that only a `global` declaration sends to the builtin is the same `LOAD_GLOBAL`
/// as the bare read (`symtable.c:analyze_name` GLOBAL_EXPLICIT / GLOBAL_IMPLICIT), resolved when it
/// RUNS (`bytecodes.c` LOAD_GLOBAL): it is left to the emitter's run-time keyed refusal
/// (`SentinelRead::Global`), so an unexecuted read changes nothing, as for every other refused
/// builtin name.
fn eg_resolves_builtin(n: &str, stack: &[Scope<'_>]) -> bool {
    eg_resolution(n, stack, true)
        && (crate::test_faults::is_active("n631_declared_read_compile_refused")
            || eg_resolution(n, stack, false))
}

/// Does a read of `n` in the innermost scope of `stack` reach the builtin (`declarations`: whether the
/// `global` declarations count)? `symtable.c:analyze_block`: a class block's sets passed to its
/// children are copied from its PARENT before its own names are analysed, so an intervening class
/// (not the reading block itself) is skipped whole: its bindings AND its `global` / `nonlocal`
/// declarations are invisible to nested code.
fn eg_resolution(n: &str, stack: &[Scope<'_>], declarations: bool) -> bool {
    let inner = stack.len() - 1;
    for (i, sc) in stack.iter().enumerate().rev() {
        if sc.kind == ScopeKind::Class
            && i != inner
            && !crate::test_faults::is_active("n631_class_decl_visible")
        {
            continue;
        }
        if declarations && sc.globals.contains(n) {
            return !stack[0].bound.contains(n);
        }
        if sc.bound.contains(n) {
            return false;
        }
    }
    true
}

fn eg_new_scope<'a>(kind: ScopeKind, params: &'a [Param], body: &'a [Stmt]) -> Scope<'a> {
    let mut sc = Scope {
        kind,
        bound: params.iter().map(|p| p.name.as_str()).collect(),
        globals: HashSet::new(),
    };
    if kind == ScopeKind::Class {
        // a class block's reads are `LOAD_NAME` (class namespace, globals, builtins): only a STORE
        // hides the builtin there, never a value-less annotation
        scope_stores_raw(body, &mut sc.bound, &mut sc.globals);
        for g in sc.globals.iter() {
            sc.bound.remove(g);
        }
    } else {
        scope_binders(body, &mut sc.bound, &mut sc.globals);
    }
    sc
}

fn eg_body<'a>(body: &'a [Stmt], stack: &mut Vec<Scope<'a>>, out: &mut Vec<&'a str>) {
    for s in body {
        let mut exprs: Vec<&'a Expr> = Vec::new();
        for_each_stmt_expr(s, &mut |e| exprs.push(e));
        if let StmtKind::AnnAssign { target, .. } = &s.kind {
            // an annotated NAME is a store / declaration context, never a load
            // (`codegen.c:codegen_annassign`; an attribute / subscript target still evaluates
            // its object, `codegen_check_ann_expr`)
            if matches!(target.kind, ExprKind::Name(_)) {
                exprs.retain(|e| !std::ptr::eq(*e, target));
            }
        }
        for e in exprs {
            eg_expr(e, stack, out);
        }
        match &s.kind {
            StmtKind::FuncDef { params, body, .. } => {
                stack.push(eg_new_scope(ScopeKind::Function, params, body));
                eg_body(body, stack, out);
                stack.pop();
            }
            StmtKind::ClassDef { body, .. } => {
                stack.push(eg_new_scope(ScopeKind::Class, &[], body));
                eg_body(body, stack, out);
                stack.pop();
            }
            _ => {
                let mut bodies: Vec<&'a [Stmt]> = Vec::new();
                for_each_child_body(s, &mut |b| bodies.push(b));
                for b in bodies {
                    eg_body(b, stack, out);
                }
            }
        }
    }
}

fn eg_expr<'a>(e: &'a Expr, stack: &mut Vec<Scope<'a>>, out: &mut Vec<&'a str>) {
    let comp = |generators: &'a [Comprehension]| {
        let mut bound = HashSet::new();
        for g in generators {
            binder_names(&g.target, &mut bound);
        }
        Scope {
            kind: ScopeKind::Function,
            bound,
            globals: HashSet::new(),
        }
    };
    match &e.kind {
        ExprKind::Name(n) => {
            if EXCEPTION_GROUP_NAMES.contains(&n.as_str()) && eg_resolves_builtin(n, stack) {
                out.push(n.as_str());
            }
        }
        ExprKind::Lambda { params, body } => {
            for p in params {
                if let Some(d) = &p.default {
                    eg_expr(d, stack, out);
                }
            }
            // the lambda's own block: its parameters and the walrus targets of its body
            let mut sc = eg_new_scope(ScopeKind::Function, params, &[]);
            block_walrus_binders(body, &mut sc.bound);
            stack.push(sc);
            eg_expr(body, stack, out);
            stack.pop();
        }
        ExprKind::ListComp { generators, .. }
        | ExprKind::SetComp { generators, .. }
        | ExprKind::GeneratorExp { generators, .. }
        | ExprKind::DictComp { generators, .. } => {
            // the first iterable is evaluated in the enclosing scope; the rest in the comprehension's
            if let Some(g0) = generators.first() {
                eg_expr(&g0.iter, stack, out);
            }
            stack.push(comp(generators));
            let mut kids: Vec<&'a Expr> = Vec::new();
            for_each_child_expr(e, &mut |c| kids.push(c));
            for c in kids {
                if generators
                    .first()
                    .is_some_and(|g0| std::ptr::eq(c, &g0.iter))
                {
                    continue;
                }
                eg_expr(c, stack, out);
            }
            stack.pop();
        }
        _ => {
            let mut kids: Vec<&'a Expr> = Vec::new();
            for_each_child_expr(e, &mut |c| kids.push(c));
            for c in kids {
                eg_expr(c, stack, out);
            }
        }
    }
}

/// Does `e` (or a sub-expression outside a lambda) await inside a comprehension frame: an async
/// generator level, or an `await` in the element / a condition / a non-first iterable (the first
/// iterable is evaluated in the enclosing frame)?
fn expr_awaits_in_comprehension(e: &Expr) -> bool {
    fn any_await(e: &Expr) -> bool {
        if matches!(e.kind, ExprKind::Await(_)) {
            return true;
        }
        if matches!(e.kind, ExprKind::Lambda { .. }) {
            return false;
        }
        let mut hit = false;
        for_each_child_expr(e, &mut |c| hit |= any_await(c));
        hit
    }
    let in_frame = |generators: &[Comprehension], elts: &[&Expr]| {
        generators.iter().any(|g| g.is_async)
            || elts.iter().any(|x| any_await(x))
            || generators.iter().any(|g| g.ifs.iter().any(any_await))
            || generators.iter().skip(1).any(|g| any_await(&g.iter))
    };
    let here = match &e.kind {
        ExprKind::ListComp { elt, generators }
        | ExprKind::SetComp { elt, generators }
        | ExprKind::GeneratorExp { elt, generators } => in_frame(generators, &[elt]),
        ExprKind::DictComp {
            key,
            value,
            generators,
        } => in_frame(generators, &[key, value]),
        ExprKind::Lambda { .. } => return false,
        _ => false,
    };
    if here {
        return true;
    }
    let mut hit = false;
    for_each_child_expr(e, &mut |c| hit |= expr_awaits_in_comprehension(c));
    hit
}

/// 609b r1 S2: every `return f(...)` of a def body (not of its nested defs / classes): `(g, f)`.
fn collect_returned_calls<'a>(g: &'a str, body: &'a [Stmt], out: &mut Vec<(&'a str, &'a str)>) {
    for s in body {
        match &s.kind {
            StmtKind::Return(Some(e)) => {
                if let Some(f) = bare_call_name(e) {
                    out.push((g, f));
                }
            }
            StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. } => {}
            _ => {
                let mut bodies: Vec<&'a [Stmt]> = Vec::new();
                for_each_child_body(s, &mut |b| bodies.push(b));
                for b in bodies {
                    collect_returned_calls(g, b, out);
                }
            }
        }
    }
}

/// `expr_awaits_in_comprehension` over a coroutine body (nested defs / classes are their own
/// frames; their decorators / defaults / bases are evaluated here and are walked).
fn body_awaits_in_comprehension(body: &[Stmt]) -> bool {
    body.iter().any(|s| {
        let mut hit = false;
        for_each_stmt_expr(s, &mut |e| hit |= expr_awaits_in_comprehension(e));
        if hit {
            return true;
        }
        if matches!(s.kind, StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. }) {
            return false;
        }
        let mut sub = false;
        for_each_child_body(s, &mut |b| sub |= body_awaits_in_comprehension(b));
        sub
    })
}

/// Is `attr` refused on a static receiver of `kind` (`"bytes"` / `"bytearray"`)?
pub fn bytes_method_refused(kind: &str, attr: &str) -> bool {
    BYTES_REFUSED.contains(&attr)
        || (kind == "bytearray" && BYTEARRAY_REFUSED_EXTRA.contains(&attr))
}

/// The syntactic position of the expression being visited — the only context a rule needs.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Ctx {
    /// Any ordinary value position.
    Value,
    /// The callee of a call.
    Callee,
    /// The base of an attribute access; `store` = the attribute is a store / `del` target.
    AttrBase { store: bool },
    /// The operand of `await`.
    Await,
}

/// Where an argument lands: a positional index or a keyword.
type ArgPos<'a> = Result<usize, &'a str>;

#[derive(Default)]
struct Walker<'a> {
    /// Every name the module binds anywhere (any scope) — the user's names.
    bound: HashSet<&'a str>,
    /// Names bound by an `async def` anywhere in the module.
    async_defs: HashSet<&'a str>,
    /// B4: `def g(p0, p1, …)` → its positional parameter names (a method drops `self`), one list
    /// per def of that name — the arm through which `g(f())` hands a coroutine to the protocol
    /// call inside `g`.
    fn_params: HashMap<&'a str, Vec<Vec<&'a str>>>,
    /// B4: `x = f()` / `x: T = f()` / `(x := f())` with a bare-name callee: `(x, f)`.
    bound_from_call: Vec<(&'a str, &'a str)>,
    /// B4: `g(…, f(), …)` / `o.g(…, f(), …)` with a bare-name argument callee: `(g, where, f)`.
    arg_flows: Vec<(&'a str, ArgPos<'a>, &'a str)>,
    /// B4: plain-name receivers of a NON-awaited `.send(` / `.throw(` / `.close(` call.
    driven_names: HashSet<&'a str>,
    /// B4, after `resolve`: the coroutine-protocol EVIDENCE — a driven name that is bound from an
    /// un-awaited `async def` call or is a parameter that receives one.
    evidenced: HashSet<&'a str>,
    /// Depth of `class` bodies being collected (a def directly inside one is a method).
    class_depth: usize,
    /// 609c: the module's classes with a builtin base (directly or through another of them).
    builtin_sub: HashSet<&'a str>,
    /// 609b: the module carries coroutine-protocol evidence (protocol mode).
    protocol: bool,
    /// 609b r1 B1: the awaitable-protocol evidence — a class defining `__await__`, or
    /// `types.coroutine` (`from types import coroutine`, or `<types alias>.coroutine`): only the
    /// protocol-mode `await` (`__pyAwait`) awaits these, so their module runs in protocol mode.
    awaitable_evidence: bool,
    /// 609b r1 B1: local names bound to the `types` module (`import types [as t]`).
    types_aliases: HashSet<&'a str>,
    /// 609b r1 B1: the base names of every `<name>.coroutine` attribute read.
    coroutine_attr_bases: Vec<&'a str>,
    /// 609b r1 S2: `(g, f)` — a sync def `g` that returns `f(...)` / a name bound to a lambda whose
    /// body is `f(...)`: when `f` produces a coroutine, so does `g` (resolved to a fixpoint).
    returns_call: Vec<(&'a str, &'a str)>,
    /// 609b: every coroutine function (`is_protocol_coroutine`) — its name and body, for the
    /// protocol-mode residual refusal.
    coro_defs: Vec<(&'a str, &'a [Stmt])>,
    seen: HashSet<String>,
    out: Vec<Refusal>,
}

/// The names an assignment-shaped target binds (through tuple / list / star nesting).
fn binder_names<'a>(target: &'a Expr, out: &mut HashSet<&'a str>) {
    match &target.kind {
        ExprKind::Name(n) => {
            out.insert(n.as_str());
        }
        ExprKind::Tuple(elts) | ExprKind::List(elts) => {
            for e in elts {
                binder_names(e, out);
            }
        }
        ExprKind::Starred(inner) => binder_names(inner, out),
        _ => {}
    }
}

/// The name a call is made through: `g(...)` → `g`, `o.g(...)` → `g`.
fn callee_name(func: &Expr) -> Option<&str> {
    match &func.kind {
        ExprKind::Name(g) => Some(g.as_str()),
        ExprKind::Attribute { attr, .. } => Some(attr.as_str()),
        _ => None,
    }
}

/// `f(...)` → `f`, and (609b) a METHOD call `o.f(...)` → `f`: a coroutine method's coroutine
/// (`c = K().m(); c.send(None)`) is protocol evidence too. Matched against the module's
/// `async def` names (functions AND methods); a name-level approximation — over-detection only
/// gives the module CPython's lazy coroutine semantics.
fn bare_call_name(e: &Expr) -> Option<&str> {
    match &e.kind {
        ExprKind::Call { func, .. } => callee_name(func),
        _ => None,
    }
}

/// The parameter an argument at `pos` binds in a def with positional `params`.
fn param_at<'a>(params: &[&'a str], pos: ArgPos<'_>) -> Option<&'a str> {
    match pos {
        Ok(i) => params.get(i).copied(),
        Err(k) => params.iter().copied().find(|p| *p == k),
    }
}

fn pattern_binders<'a>(p: &'a Pattern, out: &mut HashSet<&'a str>) {
    match p {
        Pattern::Capture(n) | Pattern::Star(Some(n)) => {
            out.insert(n.as_str());
        }
        Pattern::As { pattern, name } => {
            out.insert(name.as_str());
            pattern_binders(pattern, out);
        }
        Pattern::Keyword { pattern, .. } => pattern_binders(pattern, out),
        Pattern::Class { args, .. } | Pattern::Sequence(args) | Pattern::Or(args) => {
            for a in args {
                pattern_binders(a, out);
            }
        }
        Pattern::Mapping(items) => {
            for (_, sub) in items {
                pattern_binders(sub, out);
            }
        }
        Pattern::Wildcard | Pattern::Star(None) | Pattern::Literal(_) | Pattern::Value(_) => {}
    }
}

impl<'a> Walker<'a> {
    fn refuse(&mut self, class: &'static str, construct: &str) {
        let message = refusal_message(class, construct);
        if self.seen.insert(message.clone()) {
            self.out.push(Refusal { class, message });
        }
    }

    /// (axis D) the refusal with its table key on the FIRST line (`LINC:D:<def|attr>.<name>`).
    fn refuse_keyed(&mut self, key: &str, class: &'static str, construct: &str) {
        let message = format!("{key}: {}", refusal_message(class, construct));
        if self.seen.insert(message.clone()) {
            self.out.push(Refusal { class, message });
        }
    }

    /// a refusal whose whole message is the table's (`linc::message`, the key first).
    fn refuse_linc(&mut self, class: &'static str, message: String) {
        if self.seen.insert(message.clone()) {
            self.out.push(Refusal { class, message });
        }
    }

    fn is_bound(&self, name: &str) -> bool {
        self.bound.contains(name)
    }

    // ---- pre-pass: binders, async defs, drivers, the random bindings --------------------------

    fn collect(&mut self, body: &'a [Stmt]) {
        for s in body {
            self.collect_stmt(s);
        }
    }

    fn collect_stmt(&mut self, s: &'a Stmt) {
        match &s.kind {
            StmtKind::FuncDef {
                name,
                params,
                body,
                is_async,
                decorator_list,
                ..
            } => {
                self.bound.insert(name);
                if *is_async {
                    self.async_defs.insert(name);
                }
                if is_protocol_coroutine(*is_async, body, decorator_list) {
                    self.coro_defs.push((name, body));
                }
                if !*is_async {
                    collect_returned_calls(name, body, &mut self.returns_call);
                }
                if self.class_depth > 0 && name == "__await__" {
                    self.awaitable_evidence = true;
                }
                let mut positional: Vec<&'a str> = Vec::new();
                for p in params {
                    self.bound.insert(p.name.as_str());
                    if !p.is_args && !p.is_kwargs {
                        positional.push(p.name.as_str());
                    }
                }
                if self.class_depth > 0 && !positional.is_empty() {
                    positional.remove(0); // a method's `self` / `cls`
                }
                self.fn_params.entry(name).or_default().push(positional);
                // a nested def is a plain function again, whatever encloses the method
                let saved = std::mem::replace(&mut self.class_depth, 0);
                self.collect(body);
                self.class_depth = saved;
            }
            StmtKind::ClassDef { name, body, .. } => {
                self.bound.insert(name);
                self.class_depth += 1;
                self.collect(body);
                self.class_depth -= 1;
            }
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    binder_names(t, &mut self.bound);
                    self.record_target_binding(t, value);
                }
            }
            StmtKind::AnnAssign { target, value, .. } => {
                binder_names(target, &mut self.bound);
                if let (ExprKind::Name(n), Some(v)) = (&target.kind, value) {
                    self.record_binding(n, v);
                }
            }
            StmtKind::AugAssign { target, .. } => {
                binder_names(target, &mut self.bound);
            }
            StmtKind::For { target, iter, .. } => {
                binder_names(target, &mut self.bound);
                // 609b r1 S2: `for c in [f(1), f(2)]` binds `c` from each call of the display.
                if let (ExprKind::Name(n), ExprKind::List(elts) | ExprKind::Tuple(elts), false) = (
                    &target.kind,
                    &iter.kind,
                    crate::test_faults::is_active("js_609b_no_flow_widening"),
                ) {
                    for e in elts {
                        self.record_binding(n, e);
                    }
                }
            }
            StmtKind::Del(targets) => {
                for t in targets {
                    binder_names(t, &mut self.bound);
                }
            }
            StmtKind::With { items, .. } => {
                for it in items {
                    if let Some(v) = &it.optional_var {
                        binder_names(v, &mut self.bound);
                    }
                }
            }
            StmtKind::Import { names } => {
                for a in names {
                    let head = a
                        .alias
                        .as_deref()
                        .unwrap_or_else(|| a.name.split('.').next().unwrap_or(&a.name));
                    self.bound.insert(head);
                    if a.module_path() == "types" {
                        self.types_aliases.insert(head);
                    }
                }
            }
            StmtKind::ImportFrom { module, names, .. } => {
                for a in names {
                    let local = a.alias.as_deref().unwrap_or(&a.name);
                    if module == "types" && (a.name == "coroutine" || a.name == "*") {
                        self.awaitable_evidence = true;
                    }
                    if a.name == "*" {
                        continue;
                    }
                    self.bound.insert(local);
                }
            }
            StmtKind::Try { handlers, .. } => {
                for h in handlers {
                    if let Some(n) = &h.name {
                        self.bound.insert(n);
                    }
                }
            }
            StmtKind::Global(names) | StmtKind::Nonlocal(names) => {
                for n in names {
                    self.bound.insert(n);
                }
            }
            StmtKind::Match { cases, .. } => {
                for c in cases {
                    pattern_binders(&c.pattern, &mut self.bound);
                }
            }
            StmtKind::Expr(_)
            | StmtKind::Return(_)
            | StmtKind::If { .. }
            | StmtKind::While { .. }
            | StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass
            | StmtKind::ImportSideEffect(_)
            | StmtKind::Raise(..)
            | StmtKind::Assert { .. } => {}
        }
        // Expression-level binders and the coroutine-driver evidence, over every expression the
        // statement owns directly (walk.rs is exhaustive over ExprKind).
        let mut exprs: Vec<&'a Expr> = Vec::new();
        for_each_stmt_expr(s, &mut |e| exprs.push(e));
        for e in exprs {
            self.collect_expr(e, false);
        }
        let mut bodies: Vec<&'a [Stmt]> = Vec::new();
        for_each_child_body(s, &mut |b| bodies.push(b));
        for b in bodies {
            self.collect(b);
        }
    }

    /// `awaited`: `e` is the direct operand of `await` — a protocol-named call there is a
    /// transport (`await ws.send(m)`), never coroutine-protocol evidence.
    fn collect_expr(&mut self, e: &'a Expr, awaited: bool) {
        match &e.kind {
            ExprKind::NamedExpr { target, value } => {
                binder_names(target, &mut self.bound);
                if let ExprKind::Name(n) = &target.kind {
                    self.record_binding(n, value);
                }
            }
            ExprKind::Lambda { params, .. } => {
                for p in params {
                    self.bound.insert(p.name.as_str());
                }
            }
            ExprKind::ListComp { generators, .. }
            | ExprKind::SetComp { generators, .. }
            | ExprKind::GeneratorExp { generators, .. }
            | ExprKind::DictComp { generators, .. } => {
                for g in generators {
                    binder_names(&g.target, &mut self.bound);
                }
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                // B4 evidence (b)/(c): a plain name drives the protocol (resolved against the
                // coroutine-bound names in `resolve`; the direct form (a) is refused in `visit`).
                if let ExprKind::Attribute { value, attr, .. } = &func.kind {
                    if !awaited && COROUTINE_DRIVERS.contains(&attr.as_str()) {
                        match &value.kind {
                            ExprKind::Name(n) => {
                                self.driven_names.insert(n);
                            }
                            // 609b r1 S2: `h.c.send(None)` drives the attribute name `c`
                            ExprKind::Attribute { attr: a2, .. } => {
                                self.driven_names.insert(a2);
                            }
                            _ => {}
                        }
                    }
                }
                // B4 flow (c): a bare-name call handed to a function / method parameter.
                if let Some(g) = callee_name(func) {
                    for (i, a) in args.iter().enumerate() {
                        if let Some(f) = bare_call_name(a) {
                            self.arg_flows.push((g, Ok(i), f));
                        }
                    }
                    for k in kwargs {
                        if let (Some(kn), Some(f)) = (k.name.as_deref(), bare_call_name(&k.value)) {
                            self.arg_flows.push((g, Err(kn), f));
                        }
                    }
                }
            }
            _ => {}
        }
        if let ExprKind::Attribute { value, attr, .. } = &e.kind {
            if attr == "coroutine" {
                if let ExprKind::Name(n) = &value.kind {
                    self.coroutine_attr_bases.push(n);
                }
            }
        }
        let inner_awaited = matches!(e.kind, ExprKind::Await(_));
        let mut kids: Vec<&'a Expr> = Vec::new();
        for_each_child_expr(e, &mut |c| kids.push(c));
        for c in kids {
            self.collect_expr(c, inner_awaited);
        }
    }

    /// `name = value`: the flow B4 keys on — a call bound to a name. 609b r1 S2: a lambda
    /// whose body is a call makes `name` a coroutine-producing callable when the callee is.
    fn record_binding(&mut self, name: &'a str, value: &'a Expr) {
        match &value.kind {
            ExprKind::Call { func, .. } => {
                if let Some(f) = callee_name(func) {
                    self.bound_from_call.push((name, f));
                }
            }
            ExprKind::Lambda { body, .. } => {
                if let Some(f) = bare_call_name(body) {
                    self.returns_call.push((name, f));
                }
            }
            _ => {}
        }
    }

    /// 609b r1 S2: an assignment target's bindings — a name, an ATTRIBUTE (`h.c = f()` binds the
    /// attribute name `c`, matched name-level against `h.c.send()`), and a tuple / list target
    /// unpacking a display element-wise (`a, b = f(), g()`).
    fn record_target_binding(&mut self, target: &'a Expr, value: &'a Expr) {
        if crate::test_faults::is_active("js_609b_no_flow_widening") {
            if let ExprKind::Name(n) = &target.kind {
                self.record_binding(n, value);
            }
            return;
        }
        match (&target.kind, &value.kind) {
            (ExprKind::Name(n), _) => self.record_binding(n, value),
            (ExprKind::Attribute { attr, .. }, _) => self.record_binding(attr, value),
            (
                ExprKind::Tuple(ts) | ExprKind::List(ts),
                ExprKind::Tuple(vs) | ExprKind::List(vs),
            ) if ts.len() == vs.len() => {
                for (t, v) in ts.iter().zip(vs) {
                    self.record_target_binding(t, v);
                }
            }
            _ => {}
        }
    }

    /// B4: the names that hold an un-awaited coroutine object — bound from an `async def` call,
    /// or a parameter in the position an `async def` call is passed to — intersected with the
    /// names a non-awaited protocol call is made on. That intersection is the EVIDENCE.
    fn resolve(&mut self) {
        // 609b r1 B1: the awaitable-protocol evidence (decided once, before the flows).
        if self
            .coroutine_attr_bases
            .iter()
            .any(|b| self.types_aliases.contains(b))
        {
            self.awaitable_evidence = true;
        }
        if self.awaitable_evidence
            && !crate::test_faults::is_active("js_609b_no_awaitable_evidence")
        {
            self.protocol = true;
        }
        let widen = !crate::test_faults::is_active("js_609b_no_flow_widening");
        // 609b r1 S2: a sync def returning a coroutine-producing call (or a lambda bound to one)
        // produces coroutines too — `async_defs` becomes every coroutine-PRODUCING name.
        if widen {
            loop {
                let add: Vec<&'a str> = self
                    .returns_call
                    .iter()
                    .filter(|(g, f)| self.async_defs.contains(f) && !self.async_defs.contains(g))
                    .map(|(g, _)| *g)
                    .collect();
                if add.is_empty() {
                    break;
                }
                self.async_defs.extend(add);
            }
        }
        let mut coro_bound: HashSet<&'a str> = self
            .bound_from_call
            .iter()
            .filter(|(_, f)| self.async_defs.contains(f))
            .map(|(t, _)| *t)
            .collect();
        for (g, pos, f) in &self.arg_flows {
            if !self.async_defs.contains(f) {
                continue;
            }
            for params in self.fn_params.get(g).into_iter().flatten() {
                if let Some(p) = param_at(params, *pos) {
                    coro_bound.insert(p);
                }
            }
        }
        self.evidenced = self
            .driven_names
            .intersection(&coro_bound)
            .copied()
            .collect();
        // 609b r1 S2: an evidenced name IS protocol evidence, whatever binding shape made it (a
        // tuple-unpack / for-display / attribute binding has no single-name binding site that
        // `check_binding` would visit).
        if !self.evidenced.is_empty() {
            self.protocol = true;
        }
    }

    /// B4: the evidenced parameter `g(…)` / `o.g(…)` fills at `pos`, if any.
    fn evidenced_param(&self, g: &str, pos: ArgPos<'_>) -> Option<&'a str> {
        self.fn_params
            .get(g)
            .into_iter()
            .flatten()
            .filter_map(|params| param_at(params, pos))
            .find(|p| self.evidenced.contains(p))
    }

    /// B4 (609b): the evidence switches the module to protocol mode (no refusal).
    fn refuse_coroutine(&mut self, _f: &str, _how: &str) {
        self.protocol = true;
    }

    /// B4 arm (b): `name = f()` where `name` is an evidenced receiver.
    fn check_binding(&mut self, name: &str, value: &Expr) {
        if self.evidenced.contains(name) {
            if let Some(f) = bare_call_name(value).filter(|f| self.async_defs.contains(f)) {
                self.refuse_coroutine(f, &format!("through `{name}`"));
            }
        }
    }

    // ---- main pass -----------------------------------------------------------------------------

    fn check_body(&mut self, body: &'a [Stmt]) {
        for s in body {
            self.check_stmt(s);
        }
    }

    fn check_stmt(&mut self, s: &'a Stmt) {
        // B6: `except* E` parses as a handler whose type is a starred expression.
        if let StmtKind::Try { handlers, .. } = &s.kind {
            for h in handlers {
                if let Some(Expr {
                    kind: ExprKind::Starred(_),
                    ..
                }) = &h.exc_type
                {
                    self.refuse(CLASS_EXCEPTION_GROUP, "an `except*` handler");
                }
            }
        }
        match &s.kind {
            StmtKind::ClassDef {
                name,
                bases,
                body,
                decorator_list,
                ..
            } => {
                // 609c: a builtin subclass (its `__new__` is I3's, admitted)
                let builtin_sub = bases.iter().any(|b| match &b.kind {
                    ExprKind::Name(base) => {
                        (matches!(
                            crate::linc::decide("K", "-", base),
                            crate::linc::Decision::Admitted
                        ) && !self.is_bound(base))
                            || self.builtin_sub.contains(base.as_str())
                    }
                    _ => false,
                });
                if builtin_sub {
                    self.builtin_sub.insert(name.as_str());
                }
                for st in body {
                    if let StmtKind::FuncDef { name: m, .. } = &st.kind {
                        if crate::linc::dunder_def_refused(m) && !(builtin_sub && m == "__new__") {
                            self.refuse_keyed(
                                &crate::linc::key("D", "def", m),
                                CLASS_OBJECT_MODEL_DUNDER,
                                &format!(
                                    "class `{name}` defines `{m}`: the object-model dunder `{m}`"
                                ),
                            );
                        }
                    }
                }
                for d in decorator_list {
                    self.visit(d, Ctx::Value, false);
                }
                for b in bases {
                    self.visit(b, Ctx::Value, false);
                }
                self.check_body(body);
            }
            StmtKind::FuncDef {
                params,
                body,
                decorator_list,
                ..
            } => {
                for d in decorator_list {
                    self.visit(d, Ctx::Value, false);
                }
                for p in params {
                    if let Some(d) = &p.default {
                        self.visit(d, Ctx::Value, false);
                    }
                }
                self.check_body(body);
            }
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    if let ExprKind::Name(n) = &t.kind {
                        self.check_binding(n, value);
                    }
                }
                self.visit(value, Ctx::Value, false);
                for t in targets {
                    self.visit(t, Ctx::Value, true);
                }
            }
            StmtKind::AugAssign { target, value, .. } => {
                self.visit(target, Ctx::Value, true);
                self.visit(value, Ctx::Value, false);
            }
            StmtKind::AnnAssign { target, value, .. } => {
                if let Some(v) = value {
                    if let ExprKind::Name(n) = &target.kind {
                        self.check_binding(n, v);
                    }
                    self.visit(v, Ctx::Value, false);
                }
                self.visit(target, Ctx::Value, true);
            }
            StmtKind::Del(targets) => {
                for t in targets {
                    self.visit(t, Ctx::Value, true);
                }
            }
            StmtKind::For { target, iter, .. } => {
                self.visit(target, Ctx::Value, true);
                self.visit(iter, Ctx::Value, false);
            }
            StmtKind::With { items, .. } => {
                for it in items {
                    self.visit(&it.context_expr, Ctx::Value, false);
                    if let Some(v) = &it.optional_var {
                        self.visit(v, Ctx::Value, true);
                    }
                }
            }
            _ => {
                let mut exprs: Vec<&'a Expr> = Vec::new();
                for_each_stmt_expr(s, &mut |e| exprs.push(e));
                for e in exprs {
                    self.visit(e, Ctx::Value, false);
                }
            }
        }
        let mut bodies: Vec<&'a [Stmt]> = Vec::new();
        for_each_child_body(s, &mut |b| bodies.push(b));
        for b in bodies {
            self.check_body(b);
        }
    }

    /// The receiver's static bytes kind, when the expression shape proves it.
    fn static_bytes_kind(&self, recv: &Expr) -> Option<&'static str> {
        match &recv.kind {
            ExprKind::BytesLiteral(_) => Some("bytes"),
            ExprKind::Call { func, .. } => match &func.kind {
                ExprKind::Name(n) if n == "bytes" && !self.is_bound("bytes") => Some("bytes"),
                ExprKind::Name(n) if n == "bytearray" && !self.is_bound("bytearray") => {
                    Some("bytearray")
                }
                _ => None,
            },
            _ => None,
        }
    }

    fn visit(&mut self, e: &'a Expr, ctx: Ctx, target: bool) {
        match &e.kind {
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                match &func.kind {
                    ExprKind::Name(f) => {
                        if f == "super"
                            && !self.is_bound("super")
                            && ctx != (Ctx::AttrBase { store: false })
                        {
                            self.refuse(
                                CLASS_OBJECT_MODEL_DUNDER,
                                "`super(...)` used as a value (any position other than the base of \
                                 `super().attr` / `super().method(...)`)",
                            );
                        }
                    }
                    ExprKind::Attribute { value, attr, .. } => {
                        // B4 arm (a): the un-awaited async-def call IS the receiver of a
                        // non-awaited protocol call (`foo().send(None)`).
                        if ctx != Ctx::Await && COROUTINE_DRIVERS.contains(&attr.as_str()) {
                            if let Some(f) = bare_call_name(value) {
                                if self.async_defs.contains(f) {
                                    self.refuse_coroutine(
                                        f,
                                        &format!("directly: `{f}().{attr}()`"),
                                    );
                                }
                            }
                        }
                        if let Some(kind) = self.static_bytes_kind(value) {
                            if bytes_method_refused(kind, attr) {
                                self.refuse(
                                    CLASS_BYTES_METHOD,
                                    &format!(
                                        "`{kind}.{attr}()` on a {kind} receiver (a `__PY_SIGS` \
                                         row the PyBytes class does not implement)"
                                    ),
                                );
                            }
                        }
                    }
                    _ => {}
                }
                // B4 arm (c): an un-awaited async-def call handed to an evidenced parameter.
                if let Some(g) = callee_name(func) {
                    let mut hits: Vec<(&str, &str)> = Vec::new();
                    for (i, a) in args.iter().enumerate() {
                        if let Some(f) = bare_call_name(a).filter(|f| self.async_defs.contains(f)) {
                            if let Some(p) = self.evidenced_param(g, Ok(i)) {
                                hits.push((f, p));
                            }
                        }
                    }
                    for k in kwargs {
                        if let (Some(kn), Some(f)) = (
                            k.name.as_deref(),
                            bare_call_name(&k.value).filter(|f| self.async_defs.contains(f)),
                        ) {
                            if let Some(p) = self.evidenced_param(g, Err(kn)) {
                                hits.push((f, p));
                            }
                        }
                    }
                    for (f, p) in hits {
                        self.refuse_coroutine(f, &format!("through parameter `{p}` of `{g}`"));
                    }
                }
                self.visit(func, Ctx::Callee, false);
                for a in args {
                    self.visit(a, Ctx::Value, false);
                }
                for k in kwargs {
                    self.visit(&k.value, Ctx::Value, false);
                }
            }
            ExprKind::Attribute { value, attr, .. } => {
                // (on an unshadowed builtin TYPE receiver the type row is the specific owner of the name: its refusal,
                // with its own key, comes first -- `ValueError.__dict__` is `LINC:T:type:ValueError.__dict__`; the
                // generic object-model rule below answers only where that row does not refuse)
                let type_row_refuses = matches!(&value.kind, ExprKind::Name(t)
                    if !self.is_bound(t) && crate::linc::builtin_type_owner(t)
                        && matches!(crate::linc::decide("T", &format!("type:{t}"), attr), crate::linc::Decision::Refused(_)));
                if crate::linc::dunder_attr_refused(attr) && !type_row_refuses {
                    self.refuse_keyed(
                        &crate::linc::key("D", "attr", attr),
                        CLASS_OBJECT_MODEL_DUNDER,
                        &format!("the attribute `.{attr}` (introspection of the object model)"),
                    );
                } else if let ExprKind::Name(t) = &value.kind {
                    // `T.attr` on an UNSHADOWED builtin type (the uniform shadowing rule: a name
                    // the module binds is the user's). THE decision is the table's type-object row
                    // (`type:<T>`): a CPython name off it is refused here, the static twin of R1b; a name
                    // CPython lacks is ABSENT (CPython's AttributeError, raised at run time).
                    if !self.is_bound(t) && crate::linc::builtin_type_owner(t) {
                        let owner = format!("type:{t}");
                        if let crate::linc::Decision::Refused(_) =
                            crate::linc::decide("T", &owner, attr)
                        {
                            self.refuse_linc(
                                CLASS_LINC_TYPE_ATTR,
                                crate::linc::message("T", &owner, attr),
                            );
                        }
                    }
                }
                if attr == "__class__" && target {
                    self.refuse(
                        CLASS_OBJECT_MODEL_DUNDER,
                        "assigning or deleting `.__class__`",
                    );
                }
                self.visit(value, Ctx::AttrBase { store: target }, false);
            }
            ExprKind::Await(inner) => self.visit(inner, Ctx::Await, false),
            ExprKind::NamedExpr { target, value } => {
                if let ExprKind::Name(n) = &target.kind {
                    self.check_binding(n, value);
                }
                self.visit(value, Ctx::Value, false);
                self.visit(target, Ctx::Value, true);
            }
            ExprKind::Tuple(elts) | ExprKind::List(elts) => {
                // a target container keeps the target flag.
                for x in elts {
                    self.visit(x, Ctx::Value, target);
                }
            }
            ExprKind::Starred(inner) => self.visit(inner, Ctx::Value, target),
            _ => {
                let mut kids: Vec<&'a Expr> = Vec::new();
                for_each_child_expr(e, &mut |c| kids.push(c));
                for c in kids {
                    self.visit(c, Ctx::Value, false);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn refusals(src: &str) -> Vec<Refusal> {
        let module = pyths_parser::parse(src).expect("parse");
        check_boundaries(&module)
    }

    fn classes(src: &str) -> Vec<&'static str> {
        refusals(src).into_iter().map(|r| r.class).collect()
    }

    /// Every refusal names the construct, the version, its registered class and the lift.
    fn assert_refused(src: &str, class: &str, construct_needle: &str) {
        let rs = refusals(src);
        let hit = rs
            .iter()
            .find(|r| r.class == class)
            .unwrap_or_else(|| panic!("expected boundary:{class} for:\n{src}\ngot {rs:?}"));
        assert!(
            hit.message.contains(construct_needle),
            "message must name the construct {construct_needle:?}: {}",
            hit.message
        );
        assert!(hit.message.contains(&format!("boundary:{class}")));
        assert!(hit.message.contains("v0.2.10"));
        assert!(hit.message.contains(LIFT));
    }

    fn assert_admitted(src: &str) {
        let rs = refusals(src);
        assert!(rs.is_empty(), "must compile clean:\n{src}\ngot {rs:?}");
    }

    // ---- jsc1 R3 round 4: a class with several exception bases is CPython's `type_new` decision, made by the
    // runtime on the base OBJECTS (runtime.js `__pyBestBase`): the boundary refuses none of them.
    #[test]
    fn jsc1_exc_multi_base_is_not_a_boundary_refusal() {
        for src in [
            "class Mixed(ValueError, KeyError): pass\n",
            "class MyErr(Exception): pass\nclass Both(MyErr, LookupError): pass\n",
            "class A(ValueError): pass\nX = A\nclass C(X, KeyError): pass\n",
            "class M: pass\nclass C(M, ValueError, OSError): pass\n",
            // CPython raises `TypeError: multiple bases have instance lay-out conflict` at RUN time here
            "class Y(OSError, AttributeError): pass\n",
            "A: type = OSError\nclass Mixed(A, AttributeError): pass\n",
        ] {
            assert_admitted(src);
        }
    }

    // ---- B1 ---------------------------------------------------------------------------------
    #[test]
    fn b1_lifted_bytes_methods_are_admitted() {
        // 609a paired flip: the former B1 SPOTs (refused on main) are admitted now that every
        // `__PY_SIGS` bytes / bytearray row has a CPython-exact implementation.
        assert_admitted("print(b\"abba\".partition(b'b'))\n");
        assert_admitted("print(bytes([1]).center(5))\n");
        assert_admitted("print(bytearray(b\"foo\").center(6))\n");
        assert_admitted("print(b\"a\".join([b\"x\"]))\n");
        assert_admitted("print(bytearray(b\"ab\").resize(3))\n");
        assert_admitted("print(\"abba\".partition('b'))\n");
        assert_admitted(
            "print(b\"abba\".count(b'b'), b\"ab\".find(b'b'), b\"ab\".startswith(b'a'))\n",
        );
        assert_admitted("print(b\"ab\".decode(), b\"ab\".hex())\n");
        assert_admitted("def bytes(x):\n    return 'q'\nprint(bytes(1).center(3))\n");
        assert_admitted("x = b\"ab\"\nprint(x.upper())\n");
        assert_admitted("a = bytearray(b\"ab\")\na.append(3)\nprint(a)\n");
        assert!(BYTES_REFUSED.is_empty() && BYTEARRAY_REFUSED_EXTRA.is_empty());
    }

    /// The `BYTES_REFUSED` table is EXACTLY the runtime's gap: every `__PY_SIGS` bytes /
    /// bytearray row without a `PyBytes` / `PyByteArray` class method, minus `decode` (a
    /// prototype assignment next to its decoder, not a class-body method). Since 609a the gap is
    /// EMPTY: a NEW row without an implementation makes this RED until it is implemented or listed
    /// (and therefore refused at compile time) — the paired control of the B1 lift.
    #[test]
    fn bytes_refused_set_is_exactly_the_runtime_gap() {
        let files = pyths_runtime::runtime_package_files();
        let src_of = |needle: &str| {
            files
                .iter()
                .find(|(p, _)| p.ends_with(needle) && !p.contains("stdlib"))
                .map(|(_, s)| *s)
                .unwrap_or_else(|| panic!("runtime file {needle} not embedded"))
        };
        let operators = src_of("operators.js");
        let runtime = src_of("runtime.js");
        let class_methods = |header: &str| -> HashSet<String> {
            let start = operators.find(header).expect(header);
            let body = &operators[start + header.len()..];
            let end = body.find("\nexport ").unwrap_or(body.len());
            body[..end]
                .lines()
                .filter_map(|l| {
                    let t = l.strip_prefix("    ")?;
                    if t.starts_with(' ') {
                        return None;
                    }
                    let t = t.strip_prefix("static ").unwrap_or(t);
                    let name: String = t
                        .chars()
                        .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
                        .collect();
                    (!name.is_empty() && t[name.len()..].starts_with('(')).then_some(name)
                })
                .collect()
        };
        let bytes_impl = class_methods("export class PyBytes extends Uint8Array {");
        let ba_impl: HashSet<String> = bytes_impl
            .union(&class_methods("export class PyByteArray extends PyBytes {"))
            .cloned()
            .collect();
        let rows = |kind: &str| -> HashSet<String> {
            let key = format!("\"{kind}.");
            runtime
                .match_indices(&key)
                .map(|(i, _)| {
                    runtime[i + key.len()..]
                        .chars()
                        .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
                        .collect::<String>()
                })
                .collect()
        };
        let elsewhere: HashSet<String> = ["decode"].iter().map(|s| s.to_string()).collect();
        let expect_bytes: HashSet<String> = rows("bytes")
            .difference(&bytes_impl)
            .cloned()
            .collect::<HashSet<_>>()
            .difference(&elsewhere)
            .cloned()
            .collect();
        let expect_ba: HashSet<String> = rows("bytearray")
            .difference(&ba_impl)
            .cloned()
            .collect::<HashSet<_>>()
            .difference(&elsewhere)
            .cloned()
            .collect();
        let table_bytes: HashSet<String> = BYTES_REFUSED.iter().map(|s| s.to_string()).collect();
        let table_ba: HashSet<String> = BYTES_REFUSED
            .iter()
            .chain(BYTEARRAY_REFUSED_EXTRA)
            .map(|s| s.to_string())
            .collect();
        assert!(
            rows("bytes").len() >= 40 && rows("bytearray").len() >= 49,
            "the bytes / bytearray __PY_SIGS rows were not found"
        );
        assert!(
            bytes_impl.len() >= 39,
            "the PyBytes class methods were not found: {bytes_impl:?}"
        );
        assert_eq!(
            table_bytes, expect_bytes,
            "BYTES_REFUSED must equal the bytes rows the PyBytes class does not implement"
        );
        assert_eq!(
            table_ba, expect_ba,
            "BYTES_REFUSED + BYTEARRAY_REFUSED_EXTRA must equal the bytearray rows the \
             PyByteArray class does not implement"
        );
    }

    // ---- B2 (retired, 609c M2) -----------------------------------------------------------------
    #[test]
    fn b2_retired_every_builtin_base_admitted() {
        // 609c M2: the primitive family is admitted too (I9) ...
        assert_admitted("class Base1:\n    pass\nclass S1(Base1, str):\n    pass\n");
        assert_admitted("class I(int):\n    pass\nclass F(float):\n    pass\n");
        // ... and so is a user `__new__` on a builtin subclass (I3), directly or through one
        assert_admitted(
            "class S(str):\n    def __new__(cls, v=''):\n        return str.__new__(cls, v)\n",
        );
        assert_admitted("class S(str):\n    pass\nclass T(S):\n    def __new__(cls):\n        return S.__new__(cls)\n");
        // the near-miss twin: a plain class's `__new__` stays B3 (609d's surface)
        assert_refused(
            "class P:\n    def __new__(cls):\n        return 1\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`__new__`",
        );
        // a user class NAMED like a builtin is no builtin base: its `__new__` stays refused
        assert_refused(
            "class str:\n    pass\nclass S(str):\n    def __new__(cls):\n        return 1\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`__new__`",
        );
        // the structural family and `bool` (a run-time TypeError, CPython's) are admitted
        assert_admitted("class Base1:\n    pass\nclass Ctuple1(Base1, tuple):\n    pass\n");
        assert_admitted(
            "class L(list):\n    pass\nclass D(dict):\n    pass\nclass B(bytes):\n    pass\n",
        );
        assert_admitted("class X(bool):\n    pass\n");
        assert_admitted("class MyExc(Exception):\n    pass\nclass S(StopIteration):\n    pass\n");
        assert_admitted("class Base:\n    pass\nclass D(Base):\n    pass\n");
        assert_admitted("class list:\n    pass\nclass L(list):\n    pass\n");
        assert_admitted("import collections\nclass D(collections.OrderedDict):\n    pass\n");
    }

    // ---- B3 ---------------------------------------------------------------------------------
    #[test]
    fn b3_object_model_dunder_refused_and_twins_admitted() {
        assert_refused(
            "class A:\n    def __new__(cls):\n        return 1\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`__new__`",
        );
        assert_refused(
            "class A:\n    def __setattr__(self, k, v):\n        pass\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`__setattr__`",
        );
        assert_refused(
            "def f(a=1):\n    pass\nprint(f.__defaults__)\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`.__defaults__`",
        );
        assert_refused(
            "def f(a: int):\n    pass\nprint(f.__annotations__)\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`.__annotations__`",
        );
        assert_refused(
            "class A:\n    pass\na = A()\nprint(a.__dict__)\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`.__dict__`",
        );
        assert_refused(
            "class A:\n    pass\nclass B:\n    pass\na = A()\na.__class__ = B\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`.__class__`",
        );
        assert_refused(
            "class A:\n    def m(self):\n        print(str(super())[:7])\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`super(...)` used as a value",
        );
        assert_refused(
            "class A:\n    def m(self):\n        super().x = 1\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`super(...)` used as a value",
        );
        assert_refused(
            "class A:\n    def m(self):\n        del super().x\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`super(...)` used as a value",
        );
        assert_refused(
            "try:\n    super(str, 0)\nexcept TypeError:\n    pass\n",
            CLASS_OBJECT_MODEL_DUNDER,
            "`super(...)`",
        );
        // near-miss twins: the admitted dunders / attributes / super forms
        assert_admitted(
            "class A:\n    def __init__(self):\n        self.x = 1\n    def __getattr__(self, n):\n        return n\n    def __repr__(self):\n        return 'A'\n    def __eq__(self, o):\n        return True\n",
        );
        assert_admitted("class B:\n    pass\nclass D(B):\n    pass\nprint([c.__name__ for c in D.__mro__])\nprint(D.__bases__)\n");
        assert_admitted("class A:\n    pass\na = A()\nprint(a.__class__.__name__)\n");
        assert_admitted(
            "class B:\n    def m(self):\n        return 1\n    x = 2\nclass C(B):\n    def m(self):\n        return super().m() + super().x + super(C, self).m()\n",
        );
        assert_admitted("class A:\n    def m(self):\n        super().__init__()\n");
    }

    // ---- B4 (609b: the protocol-mode switch) ---------------------------------------------------
    fn protocol(src: &str) -> bool {
        let module = pyths_parser::parse(src).expect("parse");
        boundary_report(&module).coroutine_protocol
    }

    /// The paired flip of the v0.2.10 refusal: every former B4 refused SPOT now compiles clean
    /// AND switches its module to protocol mode; removing the evidence (the mutation) leaves the
    /// module in the JS form.
    #[test]
    fn b4_coroutine_protocol_evidence_switches_mode() {
        for src in [
            "async def foo():\n    print('foo')\ncoro = foo()\ntry:\n    coro.send(None)\nexcept StopIteration:\n    print('done')\n",
            "def run_coro(c):\n    try:\n        c.send(None)\n    except StopIteration:\n        pass\nasync def coro0():\n    pass\nrun_coro(coro0())\n",
            "async def foo():\n    pass\nfoo().send(None)\n",
            "async def foo():\n    pass\nc = foo()\nc.close()\n",
            "async def foo():\n    pass\nc: object = foo()\nc.throw(ValueError())\n",
            "async def foo():\n    pass\nif (c := foo()):\n    c.send(None)\n",
            "class D:\n    def drive(self, c):\n        c.send(None)\nasync def coro0():\n    pass\nD().drive(coro0())\n",
            "def run_coro(c):\n    c.send(None)\nasync def coro0():\n    pass\nrun_coro(c=coro0())\n",
            // 609b: a coroutine METHOD driven by the protocol (bound, passed, direct)
            "class K:\n    async def m(self):\n        return 1\nc = K().m()\nc.send(None)\n",
            "class K:\n    async def m(self):\n        return 1\ndef d(c):\n    c.send(None)\nd(K().m())\n",
            "class K:\n    async def m(self):\n        return 1\nK().m().send(None)\n",
        ] {
            assert_admitted(src);
            assert!(protocol(src), "the evidence must switch protocol mode on:\n{src}");
        }
        // MUTATION (the control): remove the protocol evidence -> the JS form
        for src in [
            "async def foo():\n    print('foo')\ncoro = foo()\n",
            "def run_coro(c):\n    print(c)\nasync def coro0():\n    pass\nrun_coro(coro0())\n",
            "import asyncio\nasync def f(n):\n    return n\nasync def main():\n    a = await f(1)\n    b = await asyncio.gather(f(2), f(3))\n    print(a, b)\nasyncio.run(main())\n",
            "async def load():\n    pass\ndef use_effect(f, deps):\n    pass\nuse_effect(lambda: load(), [])\nresult = load()\n",
            "def gen():\n    x = yield 1\n    print(x)\ng = gen()\nnext(g)\ntry:\n    g.send('hi')\nexcept StopIteration:\n    pass\n",
        ] {
            assert_admitted(src);
            assert!(!protocol(src), "no evidence, no protocol mode:\n{src}");
        }
    }

    /// The residual refusal: in protocol mode, an await / async for inside a comprehension or
    /// generator expression of a coroutine function. Twins: the same body without protocol
    /// evidence (JS form), an await in the OUTERMOST iterable (evaluated in the coroutine's own
    /// frame), and an await inside a nested def's comprehension of a non-protocol module.
    #[test]
    fn b4_protocol_mode_refuses_await_in_a_comprehension() {
        let drive = "c = g()\ntry:\n    c.send(None)\nexcept StopIteration:\n    pass\n";
        for body in [
            "async def g():\n    return [await h(x) for x in range(2)]\n",
            "async def g():\n    return [x async for x in ag()]\n",
            "async def g():\n    return {x: await h(x) for x in range(2)}\n",
            "async def g():\n    return list(await h(x) for x in range(2))\n",
            "async def g():\n    return [x for x in range(2) if await h(x)]\n",
        ] {
            let src = format!(
                "async def h(x):\n    return x\nasync def ag():\n    yield 1\n{body}{drive}"
            );
            assert_refused(&src, CLASS_COROUTINE_AS_VALUE, "inside a comprehension");
        }
        let ok =
            "async def h(x):\n    return [x]\nasync def g():\n    return [y for y in await h(1)]\n";
        assert_admitted(&format!("{ok}{drive}"));
        assert_admitted("async def h(x):\n    return x\nasync def g():\n    return [await h(x) for x in range(2)]\n");
    }

    /// 609b review r1 B1: the awaitable-protocol evidence. A `types.coroutine` generator or a user
    /// `__await__` object is awaited correctly only by the protocol-mode `__pyAwait`, so either
    /// switches its module to protocol mode — paired with the mutant (the arm dropped -> the JS form).
    #[test]
    fn b4_r1_awaitable_evidence_switches_mode() {
        for src in [
            "import asyncio, types\n@types.coroutine\ndef t():\n    yield\nasync def m():\n    return await t()\nasyncio.run(m())\n",
            "import types as tt\nx = tt.coroutine\n",
            "from types import coroutine\n",
            "from types import coroutine as tc\n",
            "class Fut:\n    def __await__(self):\n        yield\n        return 1\n",
        ] {
            assert!(protocol(src), "awaitable evidence must switch protocol mode on:\n{src}");
            crate::test_faults::set_thread(Some("js_609b_no_awaitable_evidence"));
            let off = protocol(src);
            crate::test_faults::set_thread(None);
            assert!(!off, "the mutant (arm dropped) must leave the JS form:\n{src}");
        }
        // twins: `types` imported for something else, a `coroutine` attribute of a non-types name,
        // a def named __await__ at module level (not a class method)
        for src in [
            "import types\nprint(types.CoroutineType)\n",
            "class K:\n    coroutine = 1\nprint(K.coroutine)\n",
            "def __await__():\n    pass\n",
        ] {
            assert!(!protocol(src), "not awaitable evidence:\n{src}");
        }
    }

    /// 609b review r1 S2: the widened flows — tuple unpack, a for-target over a display of calls,
    /// an attribute store + `h.c.send()`, a sync def returning the call, a lambda bound to one —
    /// each is evidence; the mutant (widening dropped) leaves each in the JS form.
    #[test]
    fn b4_r1_widened_flows_are_evidence() {
        for src in [
            "async def f():\n    pass\na, b = f(), f()\na.send(None)\n",
            "async def f(i):\n    pass\nfor c in [f(1), f(2)]:\n    c.send(None)\n",
            "async def f():\n    pass\nclass H:\n    pass\nh = H()\nh.c = f()\nh.c.send(None)\n",
            "async def f():\n    pass\ndef make():\n    return f()\nc = make()\nc.send(None)\n",
            "async def f():\n    pass\ng = lambda: f()\nc = g()\nc.send(None)\n",
            "async def f():\n    pass\ndef make():\n    return f()\ndef make2():\n    return make()\nc = make2()\nc.send(None)\n",
        ] {
            assert_admitted(src);
            let attr = src.contains("h.c");
            assert!(protocol(src), "a widened flow must be evidence:\n{src}");
            crate::test_faults::set_thread(Some("js_609b_no_flow_widening"));
            let off = protocol(src);
            crate::test_faults::set_thread(None);
            // the attribute DRIVE arm is not under the fault: only its binding arm is
            assert!(!off || attr, "the mutant (widening dropped) must leave the JS form:\n{src}");
        }
        // twin: a sync def returning a SYNC call, driven -> no evidence
        assert!(!protocol(
            "def g():\n    return 1\ndef make():\n    return g()\nc = make()\nc.send(None)\n"
        ));
    }

    /// Review r1 B-1: `.send` / `.throw` / `.close` on a TRANSPORT (socket, WebSocket, channel,
    /// queue, file) in the same module as ordinary asyncio idioms is NOT coroutine-protocol
    /// evidence: every probe the review built compiles clean and stays in the JS form.
    #[test]
    fn b4_transport_send_in_an_asyncio_module_is_admitted() {
        for src in [
            // the websockets "broadcast" idiom: an AWAITED .send + gather(*[...])
            "import asyncio\nclass WS:\n    def __init__(self, i):\n        self.i = i\n    async def send(self, m):\n        print('send', self.i, m)\nasync def notify(ws, m):\n    await ws.send(m)\nasync def main():\n    clients = [WS(1), WS(2)]\n    await asyncio.gather(*[notify(c, 'hi') for c in clients])\nasyncio.run(main())\n",
            // a plain SYNC .send on a channel + `tasks = [...]; await gather(*tasks)`
            "import asyncio\nclass Chan:\n    def send(self, m):\n        print('chan', m)\nch = Chan()\nch.send('start')\nasync def fetch(i):\n    return i * 2\nasync def main():\n    tasks = [fetch(i) for i in range(3)]\n    print(await asyncio.gather(*tasks))\nasyncio.run(main())\n",
            // `async for` over an async GENERATOR, with an unrelated `.send`
            "import asyncio\nclass Q:\n    def send(self, x):\n        print('q', x)\nQ().send(1)\nasync def agen():\n    for i in range(3):\n        yield i\nasync def main():\n    async for x in agen():\n        print(x)\nasyncio.run(main())\n",
            // `c = work(); print(await c)` — the name is awaited, never driven
            "import asyncio\nclass Sock:\n    def send(self, b):\n        print('sock', b)\nSock().send(b'x')\nasync def work():\n    return 7\nasync def main():\n    c = work()\n    print(await c)\nasyncio.run(main())\n",
            // the fire-and-forget hook alongside a socket send
            "class Sock:\n    def send(self, m):\n        pass\nsock = Sock()\nsock.send('ping')\nasync def load():\n    pass\ndef use_effect(f, deps):\n    pass\nuse_effect(lambda: load(), [])\n",
            // `.close()` on a file in a module that also awaits coroutines
            "import asyncio\nasync def work():\n    return 1\nasync def main():\n    f = open('x.txt', 'w')\n    f.close()\n    print(await work())\nasyncio.run(main())\n",
        ] {
            assert_admitted(src);
            assert!(!protocol(src), "a transport `.send` is not protocol evidence:\n{src}");
        }
        // the evidenced-parameter arm: protocol mode, and a SYNC call at another call site of `g`
        // is untouched
        let src = "def run_coro(c):\n    c.send(None)\nasync def coro0():\n    pass\ndef plain():\n    return 1\nrun_coro(coro0())\nrun_coro(plain())\n";
        assert_admitted(src);
        assert!(protocol(src));
    }

    // ---- B5 / R24 (lifted by 609a) -------------------------------------------------------
    #[test]
    fn b5_and_r24_lifted_constructs_are_admitted() {
        // the paired flip: every former B5 / R24 refused SPOT compiles clean now
        for src in [
            "assert type(enumerate([])) == enumerate\n",
            "assert type(filter(None, [])) == filter\n",
            "assert type(map(lambda x: x, [])) == map\n",
            "print(isinstance(zip([], []), zip))\n",
            "print(isinstance(zip([], []), (map, zip)))\n",
            "print(type(reversed([])) is reversed)\n",
            "try:\n    enumerate\nexcept NameError:\n    print('SKIP')\n",
            "map = 3\nprint(map == 3)\n",
            "import random\nrandom.seed(1234)\nprint(random.random() < 1)\n",
            "import random as r\nr.seed(1)\n",
            "from random import seed\nseed(1)\n",
            "from random import seed as s\ns(1)\n",
            "import random\nprint(random.Random(42).randint(1, 100))\n",
            "from random import *\nseed(42)\nprint(randint(1, 100))\n",
            "from random import *\nr = Random(42)\n",
            "import random\ns = random.seed\ns(42)\n",
            "from random import Random as R\nr = R(7)\n",
            "import random\nR = random.Random\nr = R(7)\n",
            "import random\nr = random.Random()\nr.seed(42)\n",
            "import random as rnd\nm = rnd\nm.seed(3)\n",
            "import random\nrandom.seed(a=5)\n",
            "import random\nrandom.seed('abc')\n",
            "import random\nrandom.seed()\nrandom.seed(None)\nr = random.Random()\nprint(r.randint(1, 1))\n",
        ] {
            assert_admitted(src);
        }
    }

    // ---- the seam: emit_module surfaces every refusal as a codegen error ---------------------
    #[test]
    fn emit_module_surfaces_refusals_as_codegen_errors() {
        let src =
            "class P:\n    def __new__(cls):\n        return 1\ndef f(g):\n    return g.__code__\n";
        let module = pyths_parser::parse(src).expect("parse");
        let out = crate::codegen_certified(&module, &crate::CodegenOptions::default());
        assert_eq!(out.errors.len(), 2, "{:?}", out.errors);
        assert!(
            out.errors[0].contains("boundary:object-model-dunder")
                && out.errors[0].contains("__new__"),
            "{:?}",
            out.errors
        );
        assert!(
            out.errors[1].contains("boundary:object-model-dunder"),
            "{:?}",
            out.errors
        );
        assert!(
            out.js
                .contains("PythScribe: LINC:D:def.__new__: class `P` defines `__new__`")
                && out.errors[1].starts_with("LINC:D:attr.__code__: "),
            "the artifact must throw too"
        );
        let inline = crate::codegen_inline_checked(&module);
        assert_eq!(
            inline.errors, out.errors,
            "the inline (pyths run) path reports the same refusals"
        );
        // review r1 SF3: `run --explain` / `bundle --sourcemap` gate on the ONE emission they
        // ship, so the map-carrying emissions must report the same refusals (otherwise a single
        // emission would make the gate vacuous on those paths).
        let explain = crate::codegen_inline_with_sourcemap(
            &module,
            src,
            "t.ps",
            "t.mjs",
            &Default::default(),
        );
        assert_eq!(
            explain.errors, out.errors,
            "the --explain emission carries the refusals"
        );
        assert!(explain.source_map.is_some());
        let raw = crate::codegen_inline_with_raw_map(&module, src, "t.ps", &Default::default());
        assert_eq!(
            raw.errors, out.errors,
            "the --sourcemap emission carries the refusals"
        );
        // the twin: a clean module has no errors
        let clean = pyths_parser::parse("class L:\n    pass\nprint(L)\n").expect("parse");
        assert!(
            crate::codegen_certified(&clean, &crate::CodegenOptions::default())
                .errors
                .is_empty()
        );
    }

    #[test]
    fn classes_are_reported_in_source_order_and_deduplicated() {
        // (609c lifted builtin-subclass, 609b lifted the coroutine protocol: the two classes that
        // still refuse are object-model-dunder and 609b's protocol-mode residual -- an `await`
        // inside a comprehension of a coroutine function in a module that drives `.send()`)
        let src = "def f(g):\n    return g.__code__\ndef h(g):\n    return g.__code__\nasync def a():\n    return 1\nasync def c(xs):\n    return [await a() for x in xs]\nx = c([])\nx.send(None)\n";
        assert_eq!(
            classes(src),
            vec![CLASS_OBJECT_MODEL_DUNDER, CLASS_COROUTINE_AS_VALUE]
        );
    }

    // ---- B6 exception groups ----------------------------------------------------------------
    fn assert_group_refused(src: &str, needle: &str) {
        let rs = refusals(src);
        let hit = rs
            .iter()
            .find(|r| r.class == CLASS_EXCEPTION_GROUP)
            .unwrap_or_else(|| panic!("expected boundary:exception-group for:\n{src}\ngot {rs:?}"));
        assert!(hit.message.contains(needle), "{}", hit.message);
        assert!(hit.message.contains("boundary:exception-group"));
        assert!(
            hit.message.contains("v0.2.10")
                && hit.message.contains("exception groups have no runtime")
        );
    }

    #[test]
    fn b6_exception_group_constructs_are_refused() {
        // every position a program can name the two classes in
        for n in EXCEPTION_GROUP_NAMES {
            let needle = format!("`{n}`");
            assert_group_refused(&format!("c = {n}\n"), &needle);
            assert_group_refused(
                &format!("try:\n    c = {n}\nexcept NameError:\n    c = None\n"),
                &needle,
            );
            assert_group_refused(&format!("g = {n}('m', [ValueError(1)])\n"), &needle);
            assert_group_refused(&format!("raise {n}('m', [ValueError(1)])\n"), &needle);
            assert_group_refused(&format!("try:\n    pass\nexcept {n}:\n    pass\n"), &needle);
            assert_group_refused(
                &format!("try:\n    pass\nexcept (ValueError, {n}) as e:\n    pass\n"),
                &needle,
            );
            assert_group_refused(&format!("class G({n}):\n    pass\n"), &needle);
            assert_group_refused(&format!("def f(x={n}):\n    return x\n"), &needle);
            assert_group_refused(
                &format!("def f(e):\n    return isinstance(e, {n})\n"),
                &needle,
            );
            assert_group_refused(&format!("print({n}.__name__)\n"), &needle);
            assert_group_refused(&format!("xs = [{n}]\n"), &needle);
            assert_group_refused(&format!("f = lambda: {n}\n"), &needle);
        }
        // `except*`, every handler shape
        for h in [
            "except* ValueError:",
            "except *ValueError as eg:",
            "except* (ValueError, TypeError):",
        ] {
            assert_group_refused(&format!("try:\n    pass\n{h}\n    pass\n"), "`except*`");
        }
    }

    /// sweep2d (#631): a read that only a `global` declaration sends to the builtin is refused at
    /// compile time only where the bare read (the declarations removed) is the builtin too; otherwise
    /// it is the run-time keyed refusal (an unexecuted read changes nothing).
    const DECLARED_ONLY: &str =
        "def outer():\n    $N = 7\n    class C:\n        def f(self):\n            \
                                 global $N\n            return $N\n    return 7\n";
    const DECLARED_AND_BARE: &str =
        "def outer():\n    class C:\n        def f(self):\n            \
                                     global $N\n            return $N\n    return 7\n";

    #[test]
    fn b6_declared_read_is_compile_refused_only_with_the_bare_read() {
        for n in EXCEPTION_GROUP_NAMES {
            assert!(!read_refused(&DECLARED_ONLY.replace("$N", n)), "{n}");
            assert!(read_refused(&DECLARED_AND_BARE.replace("$N", n)), "{n}");
            assert!(
                read_refused(
                    &DECLARED_AND_BARE
                        .replace("$N", n)
                        .replace("            global $N\n".replace("$N", n).as_str(), "")
                ),
                "{n}"
            );
        }
    }

    #[test]
    fn control_n631_declared_read_compile_refused_is_red() {
        crate::test_faults::set_thread(Some("n631_declared_read_compile_refused"));
        let refused = read_refused(&DECLARED_ONLY.replace("$N", "ExceptionGroup"));
        crate::test_faults::set_thread(None);
        assert!(
            refused,
            "the round-3 compile-time refusal of the declared-only read is back under the fault"
        );
    }

    /// sweep2e (#631, `codegen.c:codegen_annassign`): an annotation without a value stores nothing,
    /// at module level, under a compound statement, beside a module-level `global`, or beside a
    /// def's `global` declaration; with a value it is a store (the binding refusal).
    const BARE_ANNOTATIONS: &[&str] = &[
        "$N: int\nprint(7)\n",
        "if True:\n    $N: int\nprint(7)\n",
        "try:\n    $N: int\nexcept Exception:\n    pass\nprint(7)\n",
        "global $N\n$N: int\nprint(7)\n",
        "def g():\n    global $N\n    return 7\n$N: int\nprint(g())\n",
        "class C:\n    $N: int\nprint(7)\n",
        "def f():\n    $N: int\n    return 7\nprint(f())\n",
    ];

    #[test]
    fn bare_annotation_is_not_a_module_store() {
        for n in [
            "id",
            "memoryview",
            "ExceptionGroup",
            "BaseExceptionGroup",
            "open",
        ] {
            for src in BARE_ANNOTATIONS {
                let src = src.replace("$N", n);
                assert!(!binding_refused(&src), "{src}");
                assert!(!read_refused(&src), "{src}");
                assert!(
                    binding_refused(&src.replace(": int", ": int = 5"))
                        || src.starts_with("class")
                        || src.starts_with("def f"),
                    "{src} with a value"
                );
            }
        }
        // B6 after a value-less annotation: a module / class read is the builtin (refused); a
        // function's read is its own local (symtable.c DEF_LOCAL), not the builtin
        assert!(read_refused("ExceptionGroup: int\nprint(ExceptionGroup)\n"));
        assert!(read_refused(
            "class C:\n    ExceptionGroup: int\n    x = ExceptionGroup\n"
        ));
        assert!(!read_refused(
            "def f():\n    ExceptionGroup: int\n    return ExceptionGroup\n"
        ));
    }

    #[test]
    fn control_n631_bare_annotation_binds_is_red() {
        crate::test_faults::set_thread(Some("n631_bare_annotation_binds"));
        let refused = binding_refused("id: int\nprint(7)\n");
        crate::test_faults::set_thread(None);
        assert!(
            refused,
            "the planted fault (value-less annotation counted as a store) must refuse `id: int`"
        );
    }

    /// sweep2c (#631): the refusal of a module-namespace binding of a refused builtin name (the
    /// BINDING refusal), told apart from the READ refusal by its message.
    fn binding_refused(src: &str) -> bool {
        refusals(src)
            .iter()
            .any(|r| r.message.contains("a binding of the builtin name"))
    }
    fn read_refused(src: &str) -> bool {
        refusals(src)
            .iter()
            .any(|r| r.message.contains("the builtin exception-group class"))
    }

    #[test]
    fn b6_exception_group_near_misses_are_admitted() {
        // paired negative controls: a binding whose every read is LOCAL / FREE (`symtable.c`
        // analyze_name) or a class-body binding read in order, and the plain `except` twin
        assert_admitted("def f(BaseExceptionGroup):\n    return BaseExceptionGroup\n");
        assert_admitted("try:\n    pass\nexcept ValueError:\n    pass\nexcept (TypeError, KeyError) as e:\n    pass\n");
        assert_admitted("x = [*range(3)]\nprint(x, 'ExceptionGroup')\n");
        assert_admitted("class K:\n    ExceptionGroup = 1\nprint(K.ExceptionGroup)\n");
        assert_admitted("def f():\n    ExceptionGroup = 1\n    def g():\n        return ExceptionGroup\n    return g()\n");
        assert_admitted("print([ExceptionGroup for ExceptionGroup in range(2)])\n");
        assert_admitted("f = lambda ExceptionGroup: ExceptionGroup\nprint(f(1))\n");
        assert_admitted("def f():\n    return (ExceptionGroup := 3)\nprint(f())\n");
        assert_admitted("def f():\n    x = 0\n    def g():\n        nonlocal x\n        x = 1\n    g()\n    return x\n");
    }

    /// sweep2c (#631): every MODULE-namespace binding form of a refused builtin name is refused
    /// with the read refusal's key (`LINC:B:builtins.<name>`), whatever the name.
    const MODULE_REBINDINGS: &[&str] = &[
        "ExceptionGroup = ValueError\nprint(ExceptionGroup('x'))\n",
        "class ExceptionGroup(Exception):\n    pass\nraise ExceptionGroup('m')\n",
        "from mod import ExceptionGroup\nprint(ExceptionGroup)\n",
        "import mod as ExceptionGroup\n",
        "try:\n    pass\nexcept ValueError as ExceptionGroup:\n    print(ExceptionGroup)\n",
        "def f():\n    global ExceptionGroup\n    ExceptionGroup = 1\nf()\nprint(ExceptionGroup)\n",
        "for ExceptionGroup in []:\n    pass\n",
        "with open('x') as id:\n    pass\n",
        "def memoryview():\n    pass\n",
        "id: int = 3\n",
        "id += 1\n",
        "del id\n",
        "if True:\n    input = 1\n",
        "print([(open := i) for i in range(2)])\n",
        "match 1:\n    case exit:\n        pass\n",
        "class C:\n    global quit\n    quit = 1\n",
        "def f():\n    def g():\n        global help\n        help = 1\n",
    ];

    #[test]
    fn b6_module_namespace_rebinding_is_refused() {
        for src in MODULE_REBINDINGS {
            assert!(binding_refused(src), "{src:?} must be refused as a binding");
            assert!(
                refusals(src)
                    .iter()
                    .any(|r| r.message.starts_with("LINC:B:builtins.")),
                "{src:?}: the refusal leads with the LINC:B key"
            );
        }
    }

    #[test]
    fn control_n631_module_rebind_admitted_is_red() {
        crate::test_faults::set_thread(Some("n631_module_rebind_admitted"));
        let refused = MODULE_REBINDINGS
            .iter()
            .filter(|s| binding_refused(s))
            .count();
        crate::test_faults::set_thread(None);
        assert_eq!(
            refused, 0,
            "the planted fault must admit every module rebinding"
        );
    }

    #[test]
    fn control_n631_census_skips_for_is_red() {
        let src = "for ExceptionGroup in []:\n    pass\n";
        crate::test_faults::set_thread(Some("n631_census_skips_for"));
        let refused = binding_refused(src);
        crate::test_faults::set_thread(None);
        assert!(
            !refused,
            "the planted fault (for targets skipped) must admit the for binding"
        );
    }

    /// sweep2c (#631, `symtable.c:analyze_block`): a class between the binder and a nested read is
    /// skipped whole, its `global` declaration included: the read is the enclosing function's.
    const CLASS_TRANSPARENT: &[&str] = &[
        "def outer():\n    ExceptionGroup = 7\n    class C:\n        global ExceptionGroup\n        def f(self):\n            return ExceptionGroup\n    return C().f()\nprint(outer())\n",
        "def outer():\n    ExceptionGroup = 7\n    class C:\n        global ExceptionGroup\n        g = lambda self: ExceptionGroup\n    return C().g()\nprint(outer())\n",
        "def outer():\n    ExceptionGroup = 7\n    class C:\n        global ExceptionGroup\n        xs = [ExceptionGroup for _ in range(1)]\n    return C.xs\nprint(outer())\n",
    ];

    #[test]
    fn b6_class_declaration_is_invisible_to_nested_code() {
        for src in CLASS_TRANSPARENT {
            assert_admitted(src);
        }
    }

    /// A class binding between the module and a nested read is skipped too: the read is the builtin
    /// (refused at compile time: the bare read, no declaration involved, is the builtin as well).
    const CLASS_BINDING_SKIPPED: &str = "def outer():\n    class C:\n        ExceptionGroup = 1\n        \
                                         def f(self):\n            return ExceptionGroup\n    return C().f()\n\
                                         print(outer())\n";

    #[test]
    fn control_n631_class_decl_visible_is_red() {
        assert!(read_refused(CLASS_BINDING_SKIPPED));
        crate::test_faults::set_thread(Some("n631_class_decl_visible"));
        let refused = read_refused(CLASS_BINDING_SKIPPED);
        crate::test_faults::set_thread(None);
        // sweep2d: the class's `global` is no longer observable at compile time (a read only a
        // declaration sends to the builtin is the run-time refusal), its BINDING still is
        assert!(
            !refused,
            "the fault makes the class binding visible to the nested read"
        );
    }

    #[test]
    fn b6_exception_group_resolution_is_scope_exact() {
        // a binding in ANOTHER scope does not make this read the user's (CPython's LEGB)
        let n = "`ExceptionGroup`";
        assert_group_refused(
            "def f(ExceptionGroup):\n    return 1\nprint(ExceptionGroup)\n",
            n,
        );
        assert_group_refused(
            "class K:\n    ExceptionGroup = 1\nprint(ExceptionGroup)\n",
            n,
        );
        assert_group_refused(
            "class K:\n    ExceptionGroup = 1\n    def m(self):\n        return ExceptionGroup\n",
            n,
        );
        assert_group_refused(
            "def f():\n    ExceptionGroup = 1\ndef g():\n    return ExceptionGroup\n",
            n,
        );
        assert_group_refused(
            "print([x for ExceptionGroup in range(2)], ExceptionGroup)\n",
            n,
        );
        assert_group_refused("f = lambda ExceptionGroup: 1\nprint(ExceptionGroup)\n", n);
        assert_group_refused("print([ExceptionGroup for x in ExceptionGroup])\n", n);
        assert_group_refused("try:\n    pass\nexcept ValueError as ExceptionGroup:\n    pass\ndef g():\n    import x as ExceptionGroup\nprint(BaseExceptionGroup)\n", "`BaseExceptionGroup`");
    }

    /// #631: a `global` declaration redirects a scope's uses of the name; it binds nothing. With no
    /// store under it anywhere, every read of the name reaches the builtin.
    const GLOBAL_DECL_ONLY: &[(&str, &str)] = &[
        ("def unused():\n    global ExceptionGroup\ntry:\n    c = ExceptionGroup\nexcept NameError:\n    c = None\nprint(c is not None)\n", "`ExceptionGroup`"),
        ("def unused():\n    global BaseExceptionGroup\nprint(BaseExceptionGroup)\n", "`BaseExceptionGroup`"),
        ("def unused():\n    global ExceptionGroup\ng = ExceptionGroup('m', [ValueError(1)])\n", "`ExceptionGroup`"),
        ("class K:\n    global ExceptionGroup\nprint(ExceptionGroup)\n", "`ExceptionGroup`"),
        ("if True:\n    def u():\n        def v():\n            global ExceptionGroup\nprint(ExceptionGroup)\n", "`ExceptionGroup`"),
        ("def u():\n    global ExceptionGroup\n    return ExceptionGroup\n", "`ExceptionGroup`"),
    ];

    #[test]
    fn b6_global_declaration_is_not_a_binding() {
        for (src, n) in GLOBAL_DECL_ONLY {
            assert_group_refused(src, n);
            assert!(
                !binding_refused(src),
                "{src:?}: a declaration alone binds nothing"
            );
        }
        // a store under the declaration IS a module binding (STORE_GLOBAL): refused as one (sweep2c)
        for src in [
            "def mk():\n    global ExceptionGroup\n    ExceptionGroup = 3\nmk()\nprint(ExceptionGroup)\n",
            "class K:\n    global ExceptionGroup\n    ExceptionGroup = 3\nprint(ExceptionGroup)\n",
            "def mk():\n    global ExceptionGroup\n    for ExceptionGroup in [1]:\n        pass\nmk()\nprint(ExceptionGroup)\n",
            "global ExceptionGroup\nExceptionGroup = 'U'\nprint(ExceptionGroup)\n",
            "if True:\n    global ExceptionGroup\n    ExceptionGroup = 'U'\nprint(ExceptionGroup)\n",
        ] {
            assert!(binding_refused(src), "{src:?}");
        }
        // a module-level declaration alone binds nothing
        assert_group_refused(
            "global ExceptionGroup\nprint(ExceptionGroup)\n",
            "`ExceptionGroup`",
        );
    }

    /// sweep2b: a store under `global` at every enclosing-block expression position of the
    /// declaring scope (`symtable.c`: a lambda's defaults, a nested def's defaults / decorators, a
    /// nested class's bases / decorators, a comprehension element) binds the module name.
    const ENCLOSING_BLOCK_STORES: &[&str] = &[
        "def f():\n    global ExceptionGroup\n    (lambda x=(ExceptionGroup := 7): None)()\nf()\nprint(ExceptionGroup)\n",
        "def f():\n    global ExceptionGroup\n    (lambda *, x=(ExceptionGroup := 7): None)()\nf()\nprint(ExceptionGroup)\n",
        "def f():\n    global ExceptionGroup\n    (lambda x=[(ExceptionGroup := i) for i in [7]]: None)()\nf()\nprint(ExceptionGroup)\n",
        "def f():\n    global BaseExceptionGroup\n    if True:\n        g = lambda x=(BaseExceptionGroup := 7): x\nf()\nprint(BaseExceptionGroup)\n",
    ];

    #[test]
    fn b6_store_in_lambda_default_binds_the_module() {
        // the store binds the module name: refused as a module-namespace binding (sweep2c), not as
        // a read of the builtin
        for src in ENCLOSING_BLOCK_STORES {
            assert!(binding_refused(src) && !read_refused(src), "{src:?}");
        }
        // the lambda BODY is its own block: a walrus there binds the lambda's local, so the module
        // read still reaches the builtin
        assert_group_refused(
            "def f():\n    global ExceptionGroup\n    (lambda: (ExceptionGroup := 7))()\nf()\nprint(ExceptionGroup)\n",
            "`ExceptionGroup`",
        );
        // a lambda-local walrus binding is the lambda's own: its read there is not the builtin
        assert_admitted("f = lambda: (ExceptionGroup := 7) and ExceptionGroup\nprint(f())\n");
    }

    #[test]
    fn control_n631_lambda_defaults_skipped_is_red() {
        crate::test_faults::set_thread(Some("n631_lambda_defaults_skipped"));
        let refused = ENCLOSING_BLOCK_STORES
            .iter()
            .filter(|src| read_refused(src) && !binding_refused(src))
            .count();
        crate::test_faults::set_thread(None);
        assert_eq!(
            refused,
            ENCLOSING_BLOCK_STORES.len(),
            "the planted fault (lambda defaults skipped) must refuse every witness"
        );
    }

    #[test]
    fn control_n631_global_decl_binds_is_red() {
        crate::test_faults::set_thread(Some("n631_global_decl_binds"));
        // the planted fault counts the declaration as a module binding: the read refusal is lost
        // (the binding refusal answers instead, for a binding that does not exist)
        let misdiagnosed: Vec<&str> = GLOBAL_DECL_ONLY
            .iter()
            .filter(|(src, _)| !read_refused(src) && binding_refused(src))
            .map(|(src, _)| *src)
            .collect();
        crate::test_faults::set_thread(None);
        assert_eq!(
            misdiagnosed.len(),
            GLOBAL_DECL_ONLY.len(),
            "the planted fault must lose the read refusal of every declaration-only witness: {misdiagnosed:?}"
        );
    }
}
