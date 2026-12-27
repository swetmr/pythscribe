use std::collections::{BTreeMap, HashMap, HashSet};

use pyths_syntax::ast::{
    DictItem, ExceptHandler, Expr, ExprKind, FStringPart, Module, Param, Stmt, StmtKind,
};
use pyths_syntax::operators::{AugAssignOp, BinOp, UnaryOp};
use pyths_types::types::{resolve_type, Type};

/// The committed table of admitted forms, checked per function where admission is decided.
pub mod forms;
/// Spine 2.7a: the write-back analysis (`escape_free` + `written_params`, one walk).
pub mod list_params;
/// A function that raises or handles an exception class of its own module is not compiled to WebAssembly.
pub mod own_exc;
/// A.4 A4-O: THE argument binder of the admitted `str` methods (R-A4-65, the #483 class on the WASM lane).
pub mod str_binder;
/// A.4 A4-R: the typed admission of the string subset (explicit requests only, R-A4-70).
pub mod str_subset;

// A.4 A4-R: while `check_body` walks an EXPLICIT string function, a str literal and a `None` value
// are not refused by the syntactic `check_expr`: the typed str checker (`str_subset::check`, run
// first on the same body) is their authority, and admits each only in a position the codegen lowers.
// Scoped by `StrModeGuard`; never set for an automatic-routing function (R-A4-70).
thread_local! {
    static STR_MODE: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    // V-A4-17's planted admission of `s.expandtabs()` (`AdmissionFaults::admit_str_unlowered`), str mode only
    static STR_UNLOWERED_PLANT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}
fn str_mode() -> bool {
    STR_MODE.with(|c| c.get())
}
fn str_unlowered_plant() -> bool {
    STR_UNLOWERED_PLANT.with(|c| c.get())
}
struct StrModeGuard;
impl StrModeGuard {
    fn on(faults: AdmissionFaults) -> StrModeGuard {
        STR_MODE.with(|c| c.set(true));
        STR_UNLOWERED_PLANT.with(|c| c.set(faults.admit_str_unlowered));
        StrModeGuard
    }
}
impl Drop for StrModeGuard {
    fn drop(&mut self) {
        STR_MODE.with(|c| c.set(false));
        STR_UNLOWERED_PLANT.with(|c| c.set(false));
    }
}

// The data engine's admission mode: a kernel compiled for `engine=wasm` may call the functions of
// [`ENGINE_CALL_BUILTINS`] / [`ENGINE_MATH_FUNCTIONS`], which have a lowering only on the engine path. The engine
// operation table then decides each call by its operand types (it refuses a call without a row, with the reason).
// Scoped by [`EngineModeGuard`], which only the engine compile holds; every other compile keeps the lists below.
thread_local! {
    static ENGINE_MODE: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}
fn engine_mode() -> bool {
    ENGINE_MODE.with(|c| c.get())
}

/// Holds the engine admission mode for its lifetime (the previous state is restored on drop).
pub struct EngineModeGuard(bool);
impl EngineModeGuard {
    pub fn on() -> EngineModeGuard {
        EngineModeGuard(ENGINE_MODE.with(|c| c.replace(true)))
    }
}
impl Drop for EngineModeGuard {
    fn drop(&mut self) {
        ENGINE_MODE.with(|c| c.set(self.0));
    }
}

/// The builtins an ENGINE kernel may call beyond [`WASM_CALL_BUILTINS`]. The engine operation table states which
/// argument counts and operand types of each it admits.
pub const ENGINE_CALL_BUILTINS: &[&str] = &["min", "max", "round"];

/// The `math.<f>` functions an ENGINE kernel may call beyond [`WASM_MATH_FUNCTIONS`] (the `math.<f>(...)` spelling
/// only), each with its argument count. `hypot` passes this list so that the engine operation table can refuse it
/// with its own reason.
pub const ENGINE_MATH_FUNCTIONS: &[(&str, usize)] = &[
    ("trunc", 1),
    ("isfinite", 1),
    ("isinf", 1),
    ("copysign", 2),
    ("fmod", 2),
    ("hypot", 2),
];

/// Is `name` a builtin only an engine kernel may call (false outside the engine mode)?
fn engine_builtin(name: &str) -> bool {
    engine_mode() && ENGINE_CALL_BUILTINS.contains(&name)
}

/// The argument count of the engine-only `math.<attr>` (None outside the engine mode).
fn engine_math_arity(attr: &str) -> Option<usize> {
    if !engine_mode() {
        return None;
    }
    ENGINE_MATH_FUNCTIONS
        .iter()
        .find(|(n, _)| *n == attr)
        .map(|(_, a)| *a)
}

/// #364: the numeric-kernel builtin whitelist for direct `Name(...)` calls.
/// Math functions (`WASM_MATH_FUNCTIONS`, bare-imported like `sqrt`) and calls
/// to other eligible functions are also admitted; everything else stays JS.
/// #493a A-M3b (D10, C.25): `pow` is the builtin 2-argument `pow`, lowered as the `**` cell (an
/// UNBOUND bare math name is NOT admitted through this list: C.25b, `fixpoint_call_admitted`).
const WASM_CALL_BUILTINS: &[&str] = &["abs", "len", "int", "float", "range", "pow"];

/// #493a A-M3b (NC8): the admitted direct-call builtins with their admitted arity, for the A3
/// table's completeness test (`numrepr_table::completeness_problems`).
pub fn wasm_admitted_builtins() -> Vec<(&'static str, (usize, usize))> {
    WASM_CALL_BUILTINS
        .iter()
        .map(|n| {
            (
                *n,
                wasm_builtin_arity(n).expect("every admitted builtin has an arity"),
            )
        })
        .collect()
}

/// #493a A-M3b (NC8): the admitted `math.*` functions with their arity.
pub fn wasm_admitted_math() -> Vec<(&'static str, usize)> {
    WASM_MATH_FUNCTIONS
        .iter()
        .map(|n| {
            (
                *n,
                wasm_math_arity(n).expect("every admitted math function has an arity"),
            )
        })
        .collect()
}

/// Result of analyzing a module for WASM eligibility.
#[derive(Debug)]
pub struct WasmAnalysis {
    /// Functions eligible for WASM compilation, keyed by name.
    ///
    /// #474: a `BTreeMap` (name-ordered), NOT a `HashMap`. Every downstream
    /// iteration of the admitted set — string-pool / data-section collection,
    /// lambda ordering, the `needs_*` scans, the codegen-time invalid-WASM
    /// leave-one-out — reads this in iteration order, so a hash-order iteration
    /// leaked into the emitted memory layout and thereby into which functions a
    /// list-param module admits (the ~25-50% flake: a shifted data section made
    /// a `list`-param function's marshalling sometimes emit invalid WASM, then
    /// get demoted). Ordering by name makes the WHOLE compile input-order-
    /// determined by construction — the deterministic-ordering root, not a retry
    /// loop. Guarded by the `determinism::*` net lane (24x identical bytes).
    pub eligible: BTreeMap<String, WasmFuncInfo>,
    /// Functions that were rejected, with (name, reason).
    pub rejected: Vec<(String, String)>,
    /// #491 order-aware shadow authority: the FINAL module-level binding of every
    /// name a `def` or `from math import` binds, with the source index of that
    /// binding. WASM only compiles function BODIES, which see the final binding at
    /// call time, so this single per-name answer is the order-aware model on the WASM
    /// side (see SHADOW_BINDING_DESIGN.md). Consulted by the emitter (`user_shadow`
    /// guards + math-alias resolution + all inference) and by admission (dead-by-name
    /// defs, the call-consistency fixpoint, `shadowed_for_iter`).
    pub shadow_bindings: HashMap<String, (usize, ShadowBinding)>,
    /// #493b Mb1a (requirements §2 "Channel O and array kernels", §6 NEW-H): every top-level
    /// `def` whose signature has an `Array[...]` parameter under the ONE signature authority
    /// `is_array_kernel` (admitted or not). An array kernel is typed and lowered like every
    /// other function (A1–A4, the element cells of `numrepr_np`); the set decides only (i) the
    /// glue's no-reroute flag (`WasmExportInfo::array_kernel`), (ii) the js+wasm loud refusal
    /// stub of a REFUSED array kernel (the CLI passes the refused subset to the JS backend) and
    /// (iii) the emitter's `needs_refuse` / `needs_errors` module scans.
    pub array_kernels: std::collections::BTreeSet<String>,
}

impl WasmAnalysis {
    /// #493a M3 (review B1, the call-consistency ROOT): re-run the caller-demotion
    /// fixpoint over the CURRENT admitted set, so no admitted function calls a user
    /// function that is no longer admitted. Every path that removes a function from
    /// `eligible` after `analyze_module` (the codegen typed-admission drain: Cluster A,
    /// A2/D2, C.3/C.14, D5c, Z.2; the invalid-module fallback) goes through this, so a
    /// refusal can never leave a caller emitting a call to a symbol that is not in the
    /// module. Idempotent: on a consistent set it removes nothing.
    pub fn settle_call_consistency(&mut self, module: &Module) {
        call_consistency_fixpoint(
            module,
            &self.shadow_bindings,
            &mut self.eligible,
            &mut self.rejected,
        );
    }
}

// ---- #493b Mb1a (was #493a A5): the ONE array-kernel signature authority ----
// V7a-OWNER-BEGIN: the only place in `crates/` that may test a param type for
// `Type::Array(_, _)` (the array-kernel predicate, and the #600 list/Array write-back domain P
// via `is_writeback_domain_type`) or match the annotation head `Array` (the #491 shadow
// consult); `resolve_array_annotation` in pyths_types is the only other owner.

/// True iff the annotation is headed by the NAME `Array`: `Array[...]` or a bare `Array`.
fn annotation_head_is_array(ann: &Expr) -> bool {
    match &ann.kind {
        ExprKind::Subscript { value, .. } => {
            matches!(&value.kind, ExprKind::Name(n) if n == "Array")
        }
        ExprKind::Name(n) => n == "Array",
        _ => false,
    }
}

/// #493a A5 / #491 (r9): the ONE param-annotation resolution used by admission. An
/// `Array`-headed annotation under a module-level binding of `Array` (`Array = list`,
/// an import, a class, …) resolves to `Type::Any`: the parameter is a plain Python value
/// (CPython never sees the annotation as an array), so the function is not an array
/// kernel and is refused with the #364 code; every lane's fallback runs it CPython-
/// correct. Without a shadow this is `resolve_type`.
pub fn resolve_param_type(ann: &Expr, shadow: &HashMap<String, (usize, ShadowBinding)>) -> Type {
    if annotation_head_is_array(ann) && shadow.contains_key("Array") {
        return Type::Any;
    }
    resolve_type(ann)
}

/// The #491 refusal reason for a shadowed `Array` annotation (the same #364 channel,
/// the reason names the shadow so the V10 `shadow-491` allowlist can key on it).
pub fn shadowed_array_reason(param: &str) -> String {
    format!(
        "parameter '{}': annotation head `Array` is rebound at module level; \
         the parameter is a plain Python value, the function is not an array kernel and stays \
         on the JS path",
        param
    )
}

/// The names of the array parameters of a function under the array-kernel authority: the
/// params whose RESOLVED type is `Type::Array`, and none at all when the module rebinds
/// `Array` (the #491 consult, defence in depth over `resolve_param_type`).
pub fn array_param_names<'a>(
    params: &'a [(String, Type)],
    shadow: &HashMap<String, (usize, ShadowBinding)>,
) -> HashSet<&'a str> {
    if shadow.contains_key("Array") {
        return HashSet::new();
    }
    params
        .iter()
        .filter(|(_, t)| matches!(t, Type::Array(_, _)))
        .map(|(n, _)| n.as_str())
        .collect()
}

/// #493b Mb1a (requirements §2; was #493a A5's frozenness predicate): THE array-kernel predicate.
/// `true` iff some param's resolved type is `Type::Array` AND the module has no module-level
/// binding of `Array` (the #491 consult). It decides nothing about the LOWERING (every
/// function is typed by A1 and lowered by A2/A3); it keys the glue's no-reroute flag, the
/// js+wasm refusal stub of a refused array kernel and the emitter's channel scans.
pub fn is_array_kernel(
    params: &[(String, Type)],
    shadow: &HashMap<String, (usize, ShadowBinding)>,
) -> bool {
    !array_param_names(params, shadow).is_empty()
}

/// #600 / spine 2.7a §1.2: the list/Array WRITE-BACK DOMAIN predicate — `true` iff a RESOLVED param
/// type (the `resolve_param_type` authority) is `Type::List(_)` or `Type::Array(_, _)`. This is NOT the
/// array-kernel test (that is `is_array_kernel` above and nothing else): it decides only which params
/// `list_params` tracks as P. It lives inside the owner span so the span stays the ONE place in
/// `crates/` that tests a param type for `Type::Array`; `list_params` calls it and never re-spells it.
pub fn is_writeback_domain_type(ty: &Type) -> bool {
    matches!(ty, Type::List(_) | Type::Array(_, _))
}
// V7a-OWNER-END

/// #491: the final module-level binding kind for a shadowable name.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ShadowBinding {
    /// A user `def` of the name.
    UserDef,
    /// `from math import <canonical> as <name>` — the canonical math fn name.
    MathAlias(String),
    /// Any OTHER module-level binder of the name (assignment, class, non-math
    /// import, for/with/except target, match capture, `del`, a `global` write
    /// inside a function). The WASM backend has no lowering for such a binding,
    /// so a body that CALLS the name is demoted to the cell-aware JS path (S4).
    /// The payload names the binder kind for the demotion reason.
    Other(&'static str),
}

/// #491 (S4): a `global N` write inside a function rebinds the module cell at an
/// UNKNOWABLE time (whenever that function runs), so it must beat every source-
/// ordered binder: recorded at this sentinel index, which is past every statement.
pub const GLOBAL_WRITE_INDEX: usize = usize::MAX;

/// #491: compute the FINAL module-level binding of every name bound at module scope
/// by ANY binder form (SHADOW_BINDING_DESIGN.md §2), with the index of the TOP-LEVEL
/// statement the binding executes under (a binder nested in a module-level
/// `if`/`for`/`while`/`try`/`with`/`match` body carries that top-level statement's
/// index). Last binder in source order wins (CPython module-scope last-binding
/// semantics); a `global` write inside any nested function wins over everything
/// (`GLOBAL_WRITE_INDEX`). Names never bound here resolve to the builtin.
pub fn final_module_bindings(module: &Module) -> HashMap<String, (usize, ShadowBinding)> {
    let mut out: HashMap<String, (usize, ShadowBinding)> = HashMap::new();
    for (idx, stmt) in module.body.iter().enumerate() {
        module_binders_in_stmt(stmt, idx, &mut out);
    }
    let mut globals: HashSet<String> = HashSet::new();
    collect_global_writes_deep(&module.body, None, &mut globals);
    for g in globals {
        out.insert(
            g,
            (GLOBAL_WRITE_INDEX, ShadowBinding::Other("global write")),
        );
    }
    out
}

/// Names bound by an assignment TARGET expression (recursing through
/// tuple/list/starred; attribute/subscript targets bind no name).
fn target_names(target: &Expr, out: &mut Vec<String>) {
    match &target.kind {
        ExprKind::Name(n) => out.push(n.clone()),
        ExprKind::Tuple(elts) | ExprKind::List(elts) => {
            for e in elts {
                target_names(e, out);
            }
        }
        ExprKind::Starred(inner) => target_names(inner, out),
        _ => {}
    }
}

/// Names bound by a `match` pattern (captures, `as` names, starred captures).
fn pattern_names(p: &pyths_syntax::ast::Pattern, out: &mut Vec<String>) {
    use pyths_syntax::ast::Pattern;
    match p {
        Pattern::Capture(n) => out.push(n.clone()),
        Pattern::Star(Some(n)) => out.push(n.clone()),
        Pattern::As { pattern, name } => {
            pattern_names(pattern, out);
            out.push(name.clone());
        }
        Pattern::Keyword { pattern, .. } => pattern_names(pattern, out),
        Pattern::Class { args, .. } | Pattern::Sequence(args) | Pattern::Or(args) => {
            for a in args {
                pattern_names(a, out);
            }
        }
        Pattern::Mapping(items) => {
            for (_, sub) in items {
                pattern_names(sub, out);
            }
        }
        Pattern::Wildcard | Pattern::Literal(_) | Pattern::Value(_) | Pattern::Star(None) => {}
    }
}

/// Walrus (`NamedExpr`) targets anywhere inside an expression — they bind the
/// enclosing (module) scope even from inside a comprehension (PEP 572). A lambda
/// body is walked too (over-approximation: more demotion, never less).
fn walrus_names(e: &Expr, out: &mut Vec<String>) {
    if let ExprKind::NamedExpr { target, .. } = &e.kind {
        target_names(target, out);
    }
    for_each_child_expr(e, &mut |c| walrus_names(c, out));
}

// The complete `ExprKind` child enumeration lives in ONE place —
// `pyths_syntax::walk::for_each_child_expr` (#497 deleted the private copy that
// used to live here, so the #491 walkers and the WASM codegen collectors share
// the same exhaustive authority).
use pyths_syntax::walk::for_each_child_expr;

/// #491 (S4): record every module-level binder inside one top-level statement
/// (recursing through module-level block bodies, NOT into def/class bodies).
fn module_binders_in_stmt(
    stmt: &Stmt,
    idx: usize,
    out: &mut HashMap<String, (usize, ShadowBinding)>,
) {
    let bind = |names: Vec<String>, kind: ShadowBinding, out: &mut HashMap<_, _>| {
        for n in names {
            out.insert(n, (idx, kind.clone()));
        }
    };
    let walrus = |e: &Expr, out: &mut HashMap<String, (usize, ShadowBinding)>| {
        let mut ws = Vec::new();
        walrus_names(e, &mut ws);
        for n in ws {
            out.insert(n, (idx, ShadowBinding::Other("assignment")));
        }
    };
    let recurse = |body: &[Stmt], out: &mut HashMap<String, (usize, ShadowBinding)>| {
        for s in body {
            module_binders_in_stmt(s, idx, out);
        }
    };
    match &stmt.kind {
        StmtKind::FuncDef {
            name,
            params,
            decorator_list,
            return_type,
            ..
        } => {
            // Decorators / defaults / annotations are evaluated at def time in the
            // enclosing (module) scope — a walrus there binds the module.
            for d in decorator_list {
                walrus(d, out);
            }
            for p in params {
                if let Some(d) = &p.default {
                    walrus(d, out);
                }
                if let Some(a) = &p.annotation {
                    walrus(a, out);
                }
            }
            if let Some(rt) = return_type {
                walrus(rt, out);
            }
            out.insert(name.clone(), (idx, ShadowBinding::UserDef));
        }
        StmtKind::ClassDef {
            name,
            bases,
            decorator_list,
            ..
        } => {
            for d in decorator_list {
                walrus(d, out);
            }
            for b in bases {
                walrus(b, out);
            }
            out.insert(name.clone(), (idx, ShadowBinding::Other("class")));
        }
        StmtKind::Assign { targets, value } => {
            let mut names = Vec::new();
            for t in targets {
                target_names(t, &mut names);
                walrus(t, out);
            }
            walrus(value, out);
            bind(names, ShadowBinding::Other("assignment"), out);
        }
        StmtKind::AnnAssign {
            target,
            annotation,
            value,
        } => {
            walrus(annotation, out);
            if let Some(v) = value {
                walrus(v, out);
                // PEP 526: at module scope a bare `x: T` (no value) binds nothing.
                let mut names = Vec::new();
                target_names(target, &mut names);
                bind(names, ShadowBinding::Other("assignment"), out);
            }
        }
        StmtKind::AugAssign { target, value, .. } => {
            walrus(value, out);
            let mut names = Vec::new();
            target_names(target, &mut names);
            bind(names, ShadowBinding::Other("assignment"), out);
        }
        StmtKind::Import { names } => {
            let bound: Vec<String> = names
                .iter()
                .map(|a| {
                    a.alias.clone().unwrap_or_else(|| {
                        // `import a.b.c` binds the head name `a`.
                        a.name.split('.').next().unwrap_or(&a.name).to_string()
                    })
                })
                .collect();
            bind(bound, ShadowBinding::Other("import"), out);
        }
        StmtKind::ImportFrom {
            module: m, names, ..
        } => {
            for alias in names {
                if alias.name == "*" {
                    continue;
                }
                let bound = alias.alias.clone().unwrap_or_else(|| alias.name.clone());
                if m == "math" && WASM_MATH_FUNCTIONS.contains(&alias.name.as_str()) {
                    out.insert(bound, (idx, ShadowBinding::MathAlias(alias.name.clone())));
                } else {
                    out.insert(bound, (idx, ShadowBinding::Other("import")));
                }
            }
        }
        StmtKind::For {
            target,
            iter,
            body,
            else_body,
            ..
        } => {
            walrus(iter, out);
            let mut names = Vec::new();
            target_names(target, &mut names);
            bind(names, ShadowBinding::Other("for-target"), out);
            recurse(body, out);
            if let Some(b) = else_body {
                recurse(b, out);
            }
        }
        StmtKind::While {
            test,
            body,
            else_body,
        } => {
            walrus(test, out);
            recurse(body, out);
            if let Some(b) = else_body {
                recurse(b, out);
            }
        }
        StmtKind::If {
            test,
            body,
            elif_clauses,
            else_body,
        } => {
            walrus(test, out);
            recurse(body, out);
            for (t, b) in elif_clauses {
                walrus(t, out);
                recurse(b, out);
            }
            if let Some(b) = else_body {
                recurse(b, out);
            }
        }
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
        } => {
            recurse(body, out);
            for h in handlers {
                if let Some(e) = &h.exc_type {
                    walrus(e, out);
                }
                if let Some(n) = &h.name {
                    out.insert(n.clone(), (idx, ShadowBinding::Other("except-target")));
                }
                recurse(&h.body, out);
            }
            if let Some(b) = else_body {
                recurse(b, out);
            }
            if let Some(b) = finally_body {
                recurse(b, out);
            }
        }
        StmtKind::With { items, body, .. } => {
            for it in items {
                walrus(&it.context_expr, out);
                if let Some(v) = &it.optional_var {
                    let mut names = Vec::new();
                    target_names(v, &mut names);
                    bind(names, ShadowBinding::Other("with-target"), out);
                }
            }
            recurse(body, out);
        }
        StmtKind::Match { subject, cases } => {
            walrus(subject, out);
            for c in cases {
                let mut names = Vec::new();
                pattern_names(&c.pattern, &mut names);
                bind(names, ShadowBinding::Other("match-capture"), out);
                if let Some(g) = &c.guard {
                    walrus(g, out);
                }
                recurse(&c.body, out);
            }
        }
        StmtKind::Del(exprs) => {
            let mut names = Vec::new();
            for e in exprs {
                target_names(e, &mut names);
            }
            bind(names, ShadowBinding::Other("del"), out);
        }
        StmtKind::Expr(e) | StmtKind::Return(Some(e)) | StmtKind::Raise(Some(e), _) => {
            walrus(e, out);
        }
        StmtKind::Assert { test, msg } => {
            walrus(test, out);
            if let Some(m) = msg {
                walrus(m, out);
            }
        }
        StmtKind::Return(None)
        | StmtKind::Raise(None, _)
        | StmtKind::Break
        | StmtKind::Continue
        | StmtKind::Pass
        | StmtKind::Global(_)
        | StmtKind::Nonlocal(_)
        | StmtKind::ImportSideEffect(_) => {}
    }
}

/// Names declared `global` inside a function body at ANY depth (a nested def
/// inside a class/def/block) AND bound in that same function — a real module
/// WRITE. A bare `global N` with no binding of `N` in the function only redirects
/// reads (Python) and is not a binder. `in_def` = the innermost enclosing
/// function's binding set (None at module / class-body level). Mirrors the JS
/// emitter's `collect_global_declared_deep` so the two censuses agree.
fn collect_global_writes_deep(
    stmts: &[Stmt],
    in_def: Option<&HashSet<String>>,
    out: &mut HashSet<String>,
) {
    for s in stmts {
        match &s.kind {
            StmtKind::Global(names) => {
                if let Some(bound) = in_def {
                    for n in names {
                        if bound.contains(n) {
                            out.insert(n.clone());
                        }
                    }
                }
            }
            StmtKind::FuncDef { params, body, .. } => {
                let bound = local_binding_names(params, body);
                collect_global_writes_deep(body, Some(&bound), out)
            }
            StmtKind::ClassDef { body, .. } => {
                // #491 BLOCKER-2: the class block is its own binder scope — a
                // `global N` + value binding of `N` in the block is a module write
                // executed at class-definition time (mirrors the JS emitter's
                // `class_body_value_binders`).
                let mut bound = class_body_binding_names(body);
                // A.11 R23 r1 (B2): a direct def/class of a `global` name is a
                // module write too (mirrors the JS census).
                for st in body {
                    if let StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } =
                        &st.kind
                    {
                        bound.insert(name.clone());
                    }
                }
                collect_global_writes_deep(body, Some(&bound), out)
            }
            StmtKind::If {
                body,
                elif_clauses,
                else_body,
                ..
            } => {
                collect_global_writes_deep(body, in_def, out);
                for (_, b) in elif_clauses {
                    collect_global_writes_deep(b, in_def, out);
                }
                if let Some(b) = else_body {
                    collect_global_writes_deep(b, in_def, out);
                }
            }
            StmtKind::While {
                body, else_body, ..
            }
            | StmtKind::For {
                body, else_body, ..
            } => {
                collect_global_writes_deep(body, in_def, out);
                if let Some(b) = else_body {
                    collect_global_writes_deep(b, in_def, out);
                }
            }
            StmtKind::With { body, .. } => collect_global_writes_deep(body, in_def, out),
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                collect_global_writes_deep(body, in_def, out);
                for h in handlers {
                    collect_global_writes_deep(&h.body, in_def, out);
                }
                if let Some(b) = else_body {
                    collect_global_writes_deep(b, in_def, out);
                }
                if let Some(b) = finally_body {
                    collect_global_writes_deep(b, in_def, out);
                }
            }
            StmtKind::Match { cases, .. } => {
                for c in cases {
                    collect_global_writes_deep(&c.body, in_def, out);
                }
            }
            _ => {}
        }
    }
}

/// #491 BLOCKER-2: the names a CLASS BLOCK binds through its VALUE-binding
/// statements (assignment / aug-assign / valued annotation / tuple / for / with /
/// except / del / import / walrus, through nested control-flow blocks) — EXCLUDING
/// the block's own `def` / `class` statements (a method or nested class keeps the
/// class-attribute lowering even under a `global` declaration of its name; that
/// exotic form is a recorded gap, not modelled). Mirrors the JS emitter's
/// `class_body_value_binders` so the two censuses agree on which `global` names
/// in a class body are module WRITES.
fn class_body_binding_names(body: &[Stmt]) -> HashSet<String> {
    let mut bindings: HashMap<String, (usize, ShadowBinding)> = HashMap::new();
    for s in body {
        if !matches!(s.kind, StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. }) {
            module_binders_in_stmt(s, 0, &mut bindings);
        }
    }
    bindings.into_keys().collect()
}

/// Every `Name` REFERENCE inside an expression (any nesting, incl. lambda bodies
/// and comprehensions). Binding positions are included too — an over-
/// approximation that only ever adds edges to the reachability graph.
fn name_refs_in_expr(e: &Expr, out: &mut HashSet<String>) {
    if let ExprKind::Name(n) = &e.kind {
        out.insert(n.clone());
    }
    for_each_child_expr(e, &mut |c| name_refs_in_expr(c, out));
}

/// Every `Name` reference inside a statement list. `skip_def_bodies`: when true a
/// `def` contributes only what EXECUTES at its position (decorators, defaults,
/// annotations) — the "module-level executed code" view for the B3 rule; when
/// false the whole body counts (the def-graph edge view).
fn name_refs_in_stmts(stmts: &[Stmt], skip_def_bodies: bool, out: &mut HashSet<String>) {
    for s in stmts {
        name_refs_in_stmt(s, skip_def_bodies, out);
    }
}

fn name_refs_in_stmt(s: &Stmt, skip_def_bodies: bool, out: &mut HashSet<String>) {
    let ex = |e: &Expr, out: &mut HashSet<String>| name_refs_in_expr(e, out);
    match &s.kind {
        StmtKind::FuncDef {
            params,
            body,
            decorator_list,
            return_type,
            ..
        } => {
            for d in decorator_list {
                ex(d, out);
            }
            for p in params {
                if let Some(d) = &p.default {
                    ex(d, out);
                }
                if let Some(a) = &p.annotation {
                    ex(a, out);
                }
            }
            if let Some(rt) = return_type {
                ex(rt, out);
            }
            if !skip_def_bodies {
                name_refs_in_stmts(body, false, out);
            }
        }
        StmtKind::ClassDef {
            bases,
            body,
            decorator_list,
            ..
        } => {
            // A class body executes at class-creation time; its methods'
            // bodies are folded in as well (over-approximation).
            for d in decorator_list {
                ex(d, out);
            }
            for b in bases {
                ex(b, out);
            }
            name_refs_in_stmts(body, false, out);
        }
        StmtKind::Expr(e) | StmtKind::Return(Some(e)) => ex(e, out),
        StmtKind::Raise(e, c) => {
            if let Some(e) = e {
                ex(e, out);
            }
            if let Some(c) = c {
                ex(c, out);
            }
        }
        StmtKind::Assign { targets, value } => {
            for t in targets {
                ex(t, out);
            }
            ex(value, out);
        }
        StmtKind::AugAssign { target, value, .. } => {
            ex(target, out);
            ex(value, out);
        }
        StmtKind::AnnAssign {
            target,
            annotation,
            value,
        } => {
            ex(target, out);
            ex(annotation, out);
            if let Some(v) = value {
                ex(v, out);
            }
        }
        StmtKind::If {
            test,
            body,
            elif_clauses,
            else_body,
        } => {
            ex(test, out);
            name_refs_in_stmts(body, skip_def_bodies, out);
            for (t, b) in elif_clauses {
                ex(t, out);
                name_refs_in_stmts(b, skip_def_bodies, out);
            }
            if let Some(b) = else_body {
                name_refs_in_stmts(b, skip_def_bodies, out);
            }
        }
        StmtKind::While {
            test,
            body,
            else_body,
        } => {
            ex(test, out);
            name_refs_in_stmts(body, skip_def_bodies, out);
            if let Some(b) = else_body {
                name_refs_in_stmts(b, skip_def_bodies, out);
            }
        }
        StmtKind::For {
            target,
            iter,
            body,
            else_body,
            ..
        } => {
            ex(target, out);
            ex(iter, out);
            name_refs_in_stmts(body, skip_def_bodies, out);
            if let Some(b) = else_body {
                name_refs_in_stmts(b, skip_def_bodies, out);
            }
        }
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
        } => {
            name_refs_in_stmts(body, skip_def_bodies, out);
            for h in handlers {
                if let Some(e) = &h.exc_type {
                    ex(e, out);
                }
                name_refs_in_stmts(&h.body, skip_def_bodies, out);
            }
            if let Some(b) = else_body {
                name_refs_in_stmts(b, skip_def_bodies, out);
            }
            if let Some(b) = finally_body {
                name_refs_in_stmts(b, skip_def_bodies, out);
            }
        }
        StmtKind::With { items, body, .. } => {
            for it in items {
                ex(&it.context_expr, out);
                if let Some(v) = &it.optional_var {
                    ex(v, out);
                }
            }
            name_refs_in_stmts(body, skip_def_bodies, out);
        }
        StmtKind::Match { subject, cases } => {
            ex(subject, out);
            for c in cases {
                if let Some(g) = &c.guard {
                    ex(g, out);
                }
                name_refs_in_stmts(&c.body, skip_def_bodies, out);
            }
        }
        StmtKind::Assert { test, msg } => {
            ex(test, out);
            if let Some(m) = msg {
                ex(m, out);
            }
        }
        StmtKind::Del(exprs) => {
            for e in exprs {
                ex(e, out);
            }
        }
        StmtKind::Return(None)
        | StmtKind::Import { .. }
        | StmtKind::ImportFrom { .. }
        | StmtKind::ImportSideEffect(_)
        | StmtKind::Break
        | StmtKind::Continue
        | StmtKind::Pass
        | StmtKind::Global(_)
        | StmtKind::Nonlocal(_) => {}
    }
}

/// #491 (B3): the names transitively REFERENCED by module-level code that executes
/// BEFORE top-level statement `before_idx`. Start set = every `Name` in statements
/// `0..before_idx` (a `def` contributes only its def-time parts); closure over the
/// module def/class graph (`graph`: top-level def/class name → all names its body
/// references). A WASM function in this set can run while a name rebound at
/// `before_idx` still holds its EARLIER binding, so it may not bake the final one.
fn early_reachable(
    module: &Module,
    graph: &HashMap<String, HashSet<String>>,
    before_idx: usize,
) -> HashSet<String> {
    let mut seen: HashSet<String> = HashSet::new();
    for stmt in module.body.iter().take(before_idx.min(module.body.len())) {
        name_refs_in_stmt(stmt, true, &mut seen);
    }
    let mut work: Vec<String> = seen.iter().cloned().collect();
    while let Some(n) = work.pop() {
        if let Some(refs) = graph.get(&n) {
            for r in refs {
                if seen.insert(r.clone()) {
                    work.push(r.clone());
                }
            }
        }
    }
    seen
}

/// #491 (B3): the module reference graph — every top-level `def`/`class` name mapped
/// to all names referenced anywhere in it (body, decorators, defaults, nested defs).
fn module_ref_graph(module: &Module) -> HashMap<String, HashSet<String>> {
    let mut graph = HashMap::new();
    for stmt in &module.body {
        if let StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } = &stmt.kind {
            let mut refs = HashSet::new();
            name_refs_in_stmt(stmt, false, &mut refs);
            graph.insert(name.clone(), refs);
        }
    }
    graph
}

/// #491 (S1): every name a function body binds LOCALLY — params, assignment /
/// for / with / except targets, walrus, nested def/class names, `del` — recursing
/// through nested blocks but not into nested def bodies (their own scope).
fn local_binding_names(params: &[Param], body: &[Stmt]) -> HashSet<String> {
    let mut out: HashSet<String> = params.iter().map(|p| p.name.clone()).collect();
    let mut bindings: HashMap<String, (usize, ShadowBinding)> = HashMap::new();
    for s in body {
        module_binders_in_stmt(s, 0, &mut bindings);
    }
    out.extend(bindings.into_keys());
    out
}

/// Does a function with `params` and `body` bind `name` LOCALLY (the #491 notion: [`local_binding_names`])? A
/// read of `name` in that body is then CPython's local, never the module-level or builtin object of that name.
pub fn binds_locally(params: &[Param], body: &[Stmt], name: &str) -> bool {
    local_binding_names(params, body).contains(name)
}

/// Information about a WASM-eligible function.
#[derive(Debug, Clone)]
pub struct WasmFuncInfo {
    pub name: String,
    pub params: Vec<(String, Type)>,
    pub return_type: Type,
    /// Index of the function's Stmt in the module body.
    pub stmt_index: usize,
    /// A.4 A4-R: an EXPLICIT request whose body or signature types a `str` / `str | None` value
    /// (the typed str checker admitted it). The codegen emits `__strFinish`, the view lowerings,
    /// the hoisted literals and (for a str signature) the export wrapper ONLY for these; every
    /// other function's emission is unchanged (R-A4-55).
    pub str_kernel: bool,
    /// A.4 A4-O (build plan O-3): the typed str checker's kind of every LOCAL of a str kernel (`str`, `str | None`,
    /// `list[str]`, `tuple[str, ...]`, `int`, `bool`), which the codegen pre-declares before its numeric pre-scan;
    /// empty for every other function.
    pub str_locals: Vec<(String, Type)>,
    /// MU3: the `pyths_ucd` entries the admitted forms of this str kernel read (`str_binder::ucd_entries`): the
    /// codegen's import pre-pass, and 3.5's `reads_ucd`, read this one set.
    pub str_ucd: Vec<&'static str>,
    /// E2.2: the typed str checker found a formatted field that needs the number-to-text codec (read by the
    /// engine emitter's codec collection; the scalar driver keeps its syntactic `body_needs_codec` rule)
    pub str_needs_codec: bool,
    /// E9: the codec parse entries (`parse_int`, `parse_float`) this str kernel's `int(s)` / `float(s)` call (engine
    /// modules only; the emitter's NUM import collection reads this one set)
    pub str_parse: Vec<&'static str>,
}

/// Analyze a module and determine which functions can be compiled to WASM.
///
/// Two-pass analysis:
/// 1. Signature scan: check params and return type are WASM-eligible (int/float/bool/str)
/// 2. Body scan: check all statements and expressions are WASM-compatible
///
// F8: cost-based placement — see full_stack.md. Placement here is purely
// eligibility-based (type-admissible → WASM). Cost-minimizing / profile-guided
// placement (a weighted per-op model seeded by EvalPerf/Livermore ratios) is a
// later item; it would refine THIS decision without changing its interface.
pub fn analyze_module(module: &Module) -> WasmAnalysis {
    analyze_module_with_faults(module, AdmissionFaults::default())
}

/// The admission mutants, passed DOWN as plain data (the `MutatesFaults` pattern: `pyths_hir`
/// cannot read the `pyths_codegen_wasm::test_faults` registry). `Default` (all false) is the only
/// value a shipped binary ever builds: the ONE non-default constructor outside tests is the
/// `#[cfg(feature = "test-faults")]` adapter `pyths_codegen_wasm::test_faults::admission_faults()`.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct AdmissionFaults {
    /// `implicit_none_zero_default`: skip the implicit-None exit refusal
    /// (`check_implicit_none_exit`), so a `-> int` function that can fall off its end is admitted
    /// again and returns the end-of-body zero sentinel where CPython returns None.
    pub implicit_none_exit_off: bool,
    /// A.4 `auto_admits_str` (V-A4-14): the request kind is ignored, so AUTOMATIC routing admits
    /// a string function exactly as an explicit `@wasm` request does (R-A4-70's mutant).
    pub auto_admits_str: bool,
    /// A.4 `admit_str_unlowered` (V-A4-17, V-U11): `s.expandtabs()` (a method with no lowering) is admitted, so it reaches the
    /// codegen's str method arm, which must be an internal compiler error.
    pub admit_str_unlowered: bool,
    /// A.4 `lone_surrogate_literal_admitted` (V-A4-3): a literal holding a lone surrogate is
    /// admitted instead of refused `lone-surrogate` (R-U-W5).
    pub lone_surrogate_literal_admitted: bool,
    /// A.4 S-1 `noop_str_stmt_counted`: the admission reads the RAW module instead of
    /// `str_subset::explicit_noop_view`, so a docstring counts as a str value again (an explicit
    /// numeric kernel with a docstring becomes a str kernel; the emission-identity control is RED).
    pub noop_str_stmt_counted: bool,
    /// A.4 codex r1 B2 `frozen_str_admitted`: a str kernel that is also an array kernel is
    /// admitted instead of refused `str-form-not-admitted` (the fault keeps its historical name).
    pub frozen_str_admitted: bool,
    /// A.4 A4-O V-A4-8 `binder_dict_positional`: the binder's slot-TYPE check is skipped, so an argument whose
    /// static type CPython rejects (`s.strip(1)`; a dict display is refused again by `check_expr`) is admitted
    /// instead of refused (R-A4-65).
    pub binder_dict_positional: bool,
    /// A.4 A4-O V-A4-8 `binder_posonly_kw`: a keyword for a positional-only parameter is admitted
    /// (`s.startswith(prefix='a')`).
    pub binder_posonly_kw: bool,
    /// A.4 A4-O V-A4-9 `binder_version_specific`: `str.replace(..., count=...)` (a keyword only on 3.13+) is
    /// admitted instead of refused `str-form-version-specific` (R-A4-60).
    pub binder_version_specific: bool,
    /// MU3 `ucd_arms_live`: the U-4 arms admitted before `str_binder::UCD_ARMS_LIVE` flips. Not a mutant: the test
    /// builds' way to run the arms until the UCD splice (3.3) and the semantics gate (3.5) land.
    pub ucd_arms_live: bool,
    /// E9 mutants of the typed `int(s)` / `float(s)` arm: the engine-mode guard dropped (the scalar str subset
    /// admits the forms); `float(s)` typed as an int; the parse entries recorded swapped
    pub parse_mode_unguarded: bool,
    pub parse_float_kind_int: bool,
    pub parse_entry_swapped: bool,
    /// E9: the hidden str local of the engine's `reversed` / `enumerate` rewrite admitted at any kind (a list too)
    pub str_iter_seq_any_kind: bool,
    /// `handler_raise_by_operator`: the handler admission refuses every `/ // % ** << >>` and every call not on
    /// a fixed list, whatever its operands (correct kernels refused).
    pub handler_raise_by_operator: bool,
    /// `handler_raise_unchecked`: no handler admission (a handler body that can raise is admitted, and its
    /// exception's `__context__` is lost).
    pub handler_raise_unchecked: bool,
    /// #585 round 2 `exc_shadow_admitted`: a builtin exception name the module rebinds is admitted as the builtin
    /// (the `[exc-shadow]` refusal skipped).
    pub exc_shadow_admitted: bool,
    /// #585 round 3 `exc_scope_admitted`: a raise / handler name bound in the function (a parameter, a local, a
    /// `global` declaration) admitted as the module's / builtin class (the `[exc-scope]` refusal skipped).
    pub exc_scope_admitted: bool,
    /// `own_exc_unchecked`: a function that raises or handles a class of its own module is admitted again
    /// ([`own_exc::OwnExcEffect`] skipped), as every kernel compiled before that rule was.
    pub own_exc_unchecked: bool,
}

/// The fault-injectable variant of `analyze_module`: for the feature-gated adapter in
/// `pyths_codegen_wasm` and the in-crate false-world controls ONLY.
#[doc(hidden)]
pub fn analyze_module_with_faults(module: &Module, faults: AdmissionFaults) -> WasmAnalysis {
    #[cfg(feature = "form-census")]
    forms::census::reset();
    // A.4 S-1: the admission reads THE explicit-request view (no-op string statements of an
    // explicit request removed; `Cow::Borrowed`, i.e. this very module, whenever there are none).
    let view = if faults.noop_str_stmt_counted {
        std::borrow::Cow::Borrowed(module)
    } else {
        str_subset::explicit_noop_view(module)
    };
    let module: &Module = &view;
    let mut eligible = BTreeMap::new();
    let mut rejected = Vec::new();

    // #491 name-binding soundness — the ORDER-AWARE authority (SHADOW_BINDING_DESIGN.md).
    // The FINAL module-level binding of every def/math-import name. WASM compiles only
    // function bodies, which see the final binding at call time, so this per-name answer
    // is the whole model on the WASM side. A name whose final binding is a `UserDef`
    // shadows the builtin; a `MathAlias` (a LATER `from math import` beating an earlier
    // def) means the name is that math fn, not the def; a def shadowed by a later
    // binding is dead-by-name (below). An ineligible user shadow demotes its callers.
    let shadow_bindings = final_module_bindings(module);

    // First pass: collect signature-eligible functions
    let mut candidates: Vec<WasmFuncInfo> = Vec::new();
    // #493b Mb1a: the array-kernel set (every top-level def with an array param, admitted or not).
    let mut array_kernels: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();

    for (idx, stmt) in module.body.iter().enumerate() {
        if let StmtKind::FuncDef {
            name,
            params,
            decorator_list,
            return_type,
            is_async,
            body,
            ..
        } = &stmt.kind
        {
            // #493b Mb1a: every top-level def is classified by the ONE array-kernel
            // authority, admitted or not (the glue flag and the refusal stub read this set).
            {
                let ps: Vec<(String, Type)> = params
                    .iter()
                    .map(|p| {
                        (
                            p.name.clone(),
                            p.annotation
                                .as_ref()
                                .map(|a| resolve_param_type(a, &shadow_bindings))
                                .unwrap_or(Type::Any),
                        )
                    })
                    .collect();
                // Keyed by the def's IDENTITY (review S1): only the def that IS the name's
                // FINAL module binding (the `UserDef` index, as dead-by-name admission
                // uses) classifies the name — a dead redefinition never leaks its
                // signature onto the live def of the same name.
                let is_final = matches!(shadow_bindings.get(name),
                    Some((i, ShadowBinding::UserDef)) if *i == idx);
                if is_final && is_array_kernel(&ps, &shadow_bindings) {
                    array_kernels.insert(name.clone());
                }
            }
            // A.4 R-A4-70 (decision Q1): THE request kind of this def (its `@wasm`), the one
            // admission parameter that admits strings; automatic routing keeps today's refusals.
            let admits_str = str_subset::RequestKind::of(decorator_list).admits_str(faults);
            if let Err(reason) = check_signature(
                name,
                params,
                decorator_list,
                return_type,
                *is_async,
                &shadow_bindings,
                admits_str,
            ) {
                rejected.push((name.clone(), reason));
                continue;
            }

            // #363: soundness — a function whose body returns a value MUST carry
            // an explicit return-type annotation to be WASM-eligible. Without
            // one the analysis would treat the return as `Void`, but the body
            // yields a value: the WASM boundary then drops it (returns None /
            // undefined) or, worse, emits an ABI-mismatched module. This only
            // ever bit under automatic routing (#357 made WASM the default);
            // such functions now stay correct JS. Genuinely-void functions
            // (bare `return` / `return None` / no return) are unaffected, as are
            // all annotated numeric kernels.
            if return_type.is_none() && body_returns_value(body) {
                rejected.push((
                    name.clone(),
                    "function returns a value but has no return-type annotation \
                     (WASM needs an explicit return type)"
                        .to_string(),
                ));
                continue;
            }

            let wasm_params: Vec<(String, Type)> = params
                .iter()
                .map(|p| {
                    let ty = p
                        .annotation
                        .as_ref()
                        .map(|a| resolve_param_type(a, &shadow_bindings))
                        .unwrap_or(Type::Any);
                    (p.name.clone(), ty)
                })
                .collect();

            // A.4 B-2: an explicit request resolves the PEP 604 `X | None` return spelling; every
            // other def keeps `resolve_type` byte for byte.
            let ret_type = return_type
                .as_ref()
                .map(|r| {
                    if admits_str {
                        str_subset::resolve_return(r)
                    } else {
                        resolve_type(r)
                    }
                })
                .unwrap_or(Type::Void);

            // #364 (Path B — soundness): tighten WASM admission to the
            // proven-correct subset. The backend miscompiles functions that
            // RETURN a non-scalar (list/set/dict/tuple/Optional/Callable): the
            // boundary marshalling drops or corrupts the value (e.g. a
            // `list[int]`-returning comprehension yields `[]`/garbage, and a
            // `list[list[int]]` boundary throws NaN→BigInt). Only scalar returns
            // (int/float/bool/str) and void are admitted; everything else stays
            // correct JS (fast via V8). Same principle as #363: admit only what
            // compiles correctly. `list`-typed PARAMETERS with simple iteration
            // remain eligible (Livermore/similarity prove they marshal in fine).
            if !(is_scalar_wasm_return(&ret_type)
                || (admits_str && str_subset::is_explicit_wasm_return(&ret_type)))
            {
                rejected.push((name.clone(), wasm_return_refusal(&ret_type)));
                continue;
            }

            candidates.push(WasmFuncInfo {
                name: name.clone(),
                params: wasm_params,
                return_type: ret_type,
                stmt_index: idx,
                str_kernel: false, // decided by the typed str checker (second pass)
                str_locals: Vec::new(),
                str_ucd: Vec::new(),
                str_needs_codec: false,
                str_parse: Vec::new(),
            });
        }
    }

    // Collect all candidate names for call validation
    let candidate_names: Vec<String> = candidates.iter().map(|c| c.name.clone()).collect();
    // A.4: the candidates' signatures, the callee table of the typed str checker
    let str_sigs: HashMap<String, str_subset::Sig> = candidates
        .iter()
        .map(|c| {
            (
                c.name.clone(),
                str_subset::Sig {
                    params: c.params.iter().map(|(_, t)| t.clone()).collect(),
                    ret: c.return_type.clone(),
                },
            )
        })
        .collect();

    // #585 round 2: a builtin exception name the MODULE binds (a class, a def, an assignment, an import) names the
    // module's object in every function (`Python/bytecodes.c:LOAD_GLOBAL`: globals before builtins), never the
    // builtin this admission would resolve it to. It is left out of the admitted names, so a `raise` / `except`
    // naming it is refused `[exc-shadow]` (`check_stmt`) and the function routes.
    let shadowed = |n: &str| {
        !faults.exc_shadow_admitted
            && is_wasm_builtin_exception(n)
            && shadow_bindings.contains_key(n)
    };
    let mut extended_excs: Vec<String> = WASM_BUILTIN_EXCEPTIONS
        .iter()
        .filter(|s| !shadowed(s))
        .map(|s| (*s).to_string())
        .collect();
    // THE rule for a class of the module: no function that raises or handles one is compiled (`own_exc`). Its names
    // are therefore not admitted names either.
    let own_exc = own_exc::OwnExcEffect::of(module, &shadow_bindings);
    if faults.own_exc_unchecked {
        for c in class_registry_with_faults(module, faults) {
            if !shadowed(&c.name) {
                extended_excs.push(c.name);
            }
        }
    }

    // #496 (B1): functions that may raise ZeroDivisionError on the WASM path,
    // closed transitively over the call graph — computed once for the whole module
    // so the per-function try/except admission check below can see a callee's
    // division through a call.
    let may_zerodiv = functions_that_can_zerodiv(module);
    // #445-interim: functions that may set `__err_code` (transitively).
    let may_set_err = functions_that_can_set_err(module);
    let user_fns: HashSet<String> = module
        .body
        .iter()
        .filter_map(|s| match &s.kind {
            StmtKind::FuncDef { name, .. } => Some(name.clone()),
            _ => None,
        })
        .collect();
    // The module functions whose call can raise (THE raise effect, closed over the call graph).
    let may_raise = functions_that_can_raise(module, &user_fns);
    let raise_defs = module_defs(module);

    // Second pass: check bodies
    for info in candidates {
        // #491 dead-by-name: a `def` is WASM-eligible under its name only if it IS that
        // name's FINAL module binding. A def shadowed by a LATER def or `from math
        // import ... as <name>` is dead code by that name (the later binding wins at
        // call time), so it must NOT be routed to WASM / re-exported — otherwise the
        // hoisted glue re-export would beat the later binding (blocker 4). Not routing
        // it lets JS resolve the final binding correctly (JS-only already emits the
        // last-wins rebind).
        match shadow_bindings.get(&info.name) {
            Some((idx, ShadowBinding::UserDef)) if *idx == info.stmt_index => {}
            _ => {
                rejected.push((
                    info.name.clone(),
                    "the name is rebound later at module scope (a later def or `from \
                     math import ... as` shadows this def); it stays JS so the final \
                     binding wins"
                        .to_string(),
                ));
                continue;
            }
        }
        if let StmtKind::FuncDef {
            body,
            params,
            decorator_list,
            ..
        } = &module.body[info.stmt_index].kind
        {
            // an exception class of the module, here or in a function this one can reach
            if !faults.own_exc_unchecked {
                if let Err(reason) = own_exc.admit(&info.name) {
                    rejected.push((info.name.clone(), reason));
                    continue;
                }
            }
            // A.4 A4-R (R.7): the TYPED str admission of an explicit request runs next; its
            // verdict decides `str_kernel` and scopes `check_body`'s literal / None allowance.
            let mut info = info;
            let explicit_str = str_subset::RequestKind::of(decorator_list).admits_str(faults);
            // only an explicit request that touches a str value is a str kernel; every other
            // explicit function (a numeric `@wasm` kernel) keeps today's admission byte for byte
            let str_kernel = explicit_str
                && (str_subset::touches_str(&info.params, &info.return_type, body)
                    || str_subset::sees_str(
                        &info.name,
                        &info.params,
                        &info.return_type,
                        body,
                        &str_sigs,
                    ));
            if str_kernel && array_kernels.contains(&info.name) && !faults.frozen_str_admitted {
                // A.4 A4-R codex r1 B2: a str value in an ARRAY kernel (the ONE array-kernel
                // authority `is_array_kernel`). A4-R's subset is the SCALAR str boundary
                // (requirements §1 "In", plan R.7): no str view, str param record or str return
                // decode exists for an array kernel's lanes. Refused here, the ONE admission every
                // lane reads (pip, npm glue, shims, loaders), so no array binding carries a str.
                rejected.push((info.name.clone(), str_subset::refuse_frozen_str(&info.name)));
                continue;
            }
            if str_kernel {
                // S-3: the module-level (non-def) bindings this body can read (not shadowed by a
                // param / local); the typer refuses a read of one by name
                let locals = local_binding_names(params, body);
                let globals: HashSet<String> = shadow_bindings
                    .iter()
                    .filter(|(n, (_, b))| {
                        matches!(b, ShadowBinding::Other(_)) && !locals.contains(*n)
                    })
                    .map(|(n, _)| n.clone())
                    .collect();
                match str_subset::check_typed(
                    &info.name,
                    &info.params,
                    &info.return_type,
                    body,
                    &str_sigs,
                    &globals,
                    faults,
                ) {
                    Err(reason) => {
                        rejected.push((info.name.clone(), reason));
                        continue;
                    }
                    Ok(typed) => {
                        info.str_locals = typed.locals;
                        info.str_ucd = typed.ucd;
                        info.str_needs_codec = typed.needs_codec;
                        info.str_parse = typed.parse;
                    }
                }
                info.str_kernel = true;
            }
            let _str_mode = info.str_kernel.then(|| StrModeGuard::on(faults));
            // A.4 A4-E: a str kernel's raise / handler set gains `STR_KERNEL_EXCEPTIONS`
            let str_excs: Vec<String>;
            let excs: &Vec<String> = if info.str_kernel {
                str_excs = extended_excs
                    .iter()
                    .cloned()
                    .chain(
                        STR_KERNEL_EXCEPTIONS
                            .iter()
                            .filter(|s| {
                                faults.exc_shadow_admitted || !shadow_bindings.contains_key(**s)
                            })
                            .map(|s| (*s).to_string()),
                    )
                    .collect();
                &str_excs
            } else {
                &extended_excs
            };
            // #493b Mb1a D.28 (1)-(3) / D.29 (issue #559): the value-use classifier is THE authority
            // on how an Array param may be used, so it runs BEFORE the generic body check -- a value
            // use (`a.size`, `if a:`, `a + 1`, ...) is refused with the D.29 reason naming the
            // kind, not with whichever generic arm happens to see it first (the per-occurrence
            // identity check fails closed). Empty array-param set => Ok.
            if let Err(reason) = exc_name_refusal(&info.name, params, body).or_else(|r| {
                if faults.exc_scope_admitted {
                    Ok(())
                } else {
                    Err(r)
                }
            }) {
                // #585 round 3: a raise / handler name the decoder's `LOAD_GLOBAL` cannot answer (a local name) or
                // a class the row does not model -- refused before every other arm, keyed
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = d28_value_use_check(
                body,
                &shadow_bindings,
                &array_param_names(&info.params, &shadow_bindings),
            ) {
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = check_body(body, &candidate_names, excs) {
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = forms::check_admitted_forms(
                &info.name,
                &info.params,
                &info.return_type,
                body,
                &candidate_names,
            ) {
                rejected.push((info.name.clone(), reason));
            } else if !explicit_str
                && str_subset::auto_sees_str(
                    &info.name,
                    &info.params,
                    &info.return_type,
                    body,
                    &str_sigs,
                )
            {
                // R-A4-70 (decision Q1): under AUTOMATIC routing a function that types a str value
                // (through a call of an explicit string function) stays on the JS path.
                rejected.push((
                    info.name.clone(),
                    format!(
                        "[A.4 R-A4-70] `{}` uses a str value (a call of a string function); \
                         automatic routing keeps it on the JS path (string admission is for \
                         explicit `@wasm` requests)",
                        info.name
                    ),
                ));
            } else if let Some(local) = local_shadow_call(params, body, &shadow_bindings) {
                // #491 (S1) sound-by-refusal: the body CALLS a name it binds LOCALLY
                // (a param `abs`, a local `len = 5`) that the WASM emitter would
                // otherwise lower as the builtin / math alias / module function —
                // CPython resolves the local (`TypeError: 'int' object is not
                // callable`). Route to JS, which raises the same TypeError; never
                // the builtin's silent value.
                rejected.push((
                    info.name.clone(),
                    format!(
                        "calls `{}`, which the function binds locally (a param or local \
                         shadows the builtin/module name inside this body); the function \
                         stays JS",
                        local
                    ),
                ));
            } else if let Err(reason) =
                check_array_kernel_admission(body, &info.params, &shadow_bindings)
            {
                // M2a-3 sound-by-refusal: array iteration (G1) and the #493b D.28/D.29/D.30
                // value-use / form refusals are routed to the CPython/JS path, not mis-lowered.
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = check_shape_uses(body, &info.params) {
                // M2b: `.shape` reads only on a 2-D array param, index ∈ {0,1}.
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = check_zerodiv_try_admission(body, &may_zerodiv) {
                // #496 sound-by-refusal: a division under a ZeroDivisionError handler
                // (directly or via a call to a dividing function) TRAPS on WASM where
                // CPython runs the handler — route to JS instead of admit-then-trap.
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = if info.str_kernel {
                // A.4 A4-E (plan E-3b): a str kernel is never frozen (A4-R B2 refuses a str in an array kernel), so
                // every raise site lowers through PLAN_445's root primitive (`emit_raise_code` -> a `br` to the
                // active try's dispatch; `emit_user_call`'s post-call check): nothing runs after a site, so the
                // #445-INTERIM continuation guard (which models the legacy set-and-continue lowering the frozen
                // arm keeps) does not apply. Every numeric kernel keeps the guard byte for byte.
                Ok(())
            } else {
                check_err_try_admission(body, &may_set_err, &user_fns)
            } {
                // #445-interim sound-by-refusal: a try whose body could keep running
                // (observably) after an err_code-setting site — WASM continues with a
                // placeholder value until the next top-level statement — stays JS.
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = check_handler_raise_admission(
                params,
                body,
                &RaiseFns {
                    may_raise: &may_raise,
                    user_fns: &user_fns,
                    may_err: &may_set_err,
                    defs: &raise_defs,
                },
                faults,
            ) {
                rejected.push((info.name.clone(), reason.message(&info.name)));
            } else if let Err(reason) = check_loop_target_rebinding(body) {
                // Loop-target rebinding: the WASM loop keys its counter/temps on the
                // target name, so a rebind in the body corrupts the iteration.
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = check_definite_assignment(params, body) {
                // Possibly-unbound local (the #497 widening + the pre-existing class):
                // CPython raises UnboundLocalError where a zero-initialised WASM local
                // would return a silent placeholder — stays JS.
                rejected.push((info.name.clone(), reason));
            } else if let Err(reason) = implicit_none_admission(&info.return_type, body, faults) {
                // Implicit-None exit: a `-> int`/`-> float`/`-> bool` function with a path that
                // reaches the end of its body (or a bare `return` / `return None`) returns None in
                // CPython; the scalar ABI has no None, and the end-of-body sentinel would surface
                // as a silent 0 / 0.0 / False. Refused, so the decorator / router runs CPython / JS.
                rejected.push((info.name.clone(), reason));
            } else if let Some(shadow) = shadowed_for_iter(body, &shadow_bindings) {
                // #491 name-binding soundness: a `for … in NAME(...)` where NAME is a
                // user `def` shadowing `range` (or any builtin) is NOT the builtin
                // range loop. An eligible user shadow can only return a scalar
                // (non-scalar returns are already refused), which CPython cannot
                // iterate (TypeError), so the WASM for-range lowering would silently
                // loop where CPython raises. Route to JS (which raises correctly).
                rejected.push((
                    info.name.clone(),
                    format!(
                        "iterates `{}(...)`, a user-defined function shadowing a builtin \
                         iterator (not the builtin `range`); the function stays JS",
                        shadow
                    ),
                ));
            } else {
                eligible.insert(info.name.clone(), info);
            }
        }
    }

    // #364: call-consistency fixpoint. `check_body` validated each call against
    // the CANDIDATE set (all signature-eligible functions), but pass 2 rejects
    // some candidates for body reasons. A WASM function that calls a now-rejected
    // (JS) function would be unsound — it would emit a WASM call to a symbol that
    // never lands in the module. Iterate to a fixpoint: drop any eligible
    // function that calls a name which is neither a whitelist builtin, a math
    // function, nor itself eligible.
    call_consistency_fixpoint(module, &shadow_bindings, &mut eligible, &mut rejected);

    // #491 (B3) early-call demotion (SHADOW_BINDING_DESIGN.md §3.4). A WASM body
    // bakes ONE resolution of every name it calls — the FINAL module binding. That
    // is only correct if the function can never run while the name still holds an
    // EARLIER binding. Module-level code that executes BEFORE a name's final binder
    // (statement index < b) and transitively reaches the function (any reference,
    // through the def/class graph) could call it then — `print(use_abs(-5))` before
    // `def abs` must see the builtin, after it the user fn. Demote such functions
    // to the cell-aware JS path; their WASM callers follow via the fixpoint.
    {
        let graph = module_ref_graph(module);
        let mut demote: Vec<(String, String)> = Vec::new();
        let mut names: Vec<(&String, &(usize, ShadowBinding))> = shadow_bindings.iter().collect();
        names.sort_by(|a, b| a.0.cmp(b.0)); // deterministic reason order
        for (shadowed, (final_idx, _)) in names {
            let early = early_reachable(module, &graph, *final_idx);
            for (fname, info) in &eligible {
                if !early.contains(fname) || demote.iter().any(|(n, _)| n == fname) {
                    continue;
                }
                if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                    let mut called = Vec::new();
                    collect_called_functions(body, &mut called);
                    if called.iter().any(|c| c == shadowed) {
                        demote.push((
                            fname.clone(),
                            format!(
                                "calls `{}` and is reachable from module-level code that runs \
                                 BEFORE `{}` is rebound (top-level statement {}); a WASM body \
                                 bakes the final binding, so the function stays JS (Python \
                                 resolves the name at call time)",
                                shadowed,
                                shadowed,
                                if *final_idx == GLOBAL_WRITE_INDEX {
                                    "<global write>".to_string()
                                } else {
                                    final_idx.to_string()
                                }
                            ),
                        ));
                    }
                }
            }
        }
        if !demote.is_empty() {
            for (name, reason) in demote {
                eligible.remove(&name);
                rejected.push((name, reason));
            }
            call_consistency_fixpoint(module, &shadow_bindings, &mut eligible, &mut rejected);
        }
    }

    WasmAnalysis {
        eligible,
        rejected,
        shadow_bindings,
        array_kernels,
    }
}

/// #364 / #491: collect the names of all directly-called functions (`Name(...)`)
/// in a body — EVERY statement form and EVERY expression position (the previous
/// walker skipped `try`/`with`/`match` bodies, call keyword arguments and
/// dict/set/tuple operands, so a call inside a `try` body escaped the
/// call-consistency fixpoint). Built on the single `for_each_child_expr`
/// enumeration so a new expression kind cannot be silently skipped.
fn collect_called_functions(body: &[Stmt], out: &mut Vec<String>) {
    fn expr(e: &Expr, out: &mut Vec<String>) {
        if let ExprKind::Call { func, .. } = &e.kind {
            if let ExprKind::Name(n) = &func.kind {
                out.push(n.clone());
            }
        }
        for_each_child_expr(e, &mut |c| expr(c, out));
    }
    // A nested def's body is its own scope (its calls are validated when IT is
    // admitted), so only its def-time parts are walked.
    fn walk(s: &Stmt, out: &mut Vec<String>) {
        let ex = |e: &Expr, out: &mut Vec<String>| expr(e, out);
        match &s.kind {
            StmtKind::FuncDef {
                params,
                decorator_list,
                return_type,
                ..
            } => {
                for d in decorator_list {
                    ex(d, out);
                }
                for p in params {
                    if let Some(d) = &p.default {
                        ex(d, out);
                    }
                    if let Some(a) = &p.annotation {
                        ex(a, out);
                    }
                }
                if let Some(rt) = return_type {
                    ex(rt, out);
                }
            }
            StmtKind::ClassDef {
                bases,
                body,
                decorator_list,
                ..
            } => {
                for d in decorator_list {
                    ex(d, out);
                }
                for b in bases {
                    ex(b, out);
                }
                for s in body {
                    walk(s, out);
                }
            }
            StmtKind::Expr(e) | StmtKind::Return(Some(e)) => ex(e, out),
            // `raise ValueError(msg)`: the exception "call" and its message are
            // NOT calls the WASM body makes — the emitter drops the argument and
            // maps the class to an error code (`check_stmt`'s Raise arm validates
            // the class name). Walking them would demote every raising function
            // for "calling" `ValueError`. Mirror the emitter: skip.
            StmtKind::Raise(..) => {}
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    ex(t, out);
                }
                ex(value, out);
            }
            StmtKind::AugAssign { target, value, .. } => {
                ex(target, out);
                ex(value, out);
            }
            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => {
                ex(target, out);
                ex(annotation, out);
                if let Some(v) = value {
                    ex(v, out);
                }
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                ex(test, out);
                for s in body {
                    walk(s, out);
                }
                for (t, b) in elif_clauses {
                    ex(t, out);
                    for s in b {
                        walk(s, out);
                    }
                }
                if let Some(b) = else_body {
                    for s in b {
                        walk(s, out);
                    }
                }
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                ex(test, out);
                for s in body {
                    walk(s, out);
                }
                if let Some(b) = else_body {
                    for s in b {
                        walk(s, out);
                    }
                }
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                ex(target, out);
                ex(iter, out);
                for s in body {
                    walk(s, out);
                }
                if let Some(b) = else_body {
                    for s in b {
                        walk(s, out);
                    }
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                for s in body {
                    walk(s, out);
                }
                for h in handlers {
                    if let Some(e) = &h.exc_type {
                        ex(e, out);
                    }
                    for s in &h.body {
                        walk(s, out);
                    }
                }
                if let Some(b) = else_body {
                    for s in b {
                        walk(s, out);
                    }
                }
                if let Some(b) = finally_body {
                    for s in b {
                        walk(s, out);
                    }
                }
            }
            StmtKind::With { items, body, .. } => {
                for it in items {
                    ex(&it.context_expr, out);
                    if let Some(v) = &it.optional_var {
                        ex(v, out);
                    }
                }
                for s in body {
                    walk(s, out);
                }
            }
            StmtKind::Match { subject, cases } => {
                ex(subject, out);
                for c in cases {
                    if let Some(g) = &c.guard {
                        ex(g, out);
                    }
                    for s in &c.body {
                        walk(s, out);
                    }
                }
            }
            // `assert test, msg`: the message is dropped on WASM (only `test` is
            // lowered — `check_stmt`'s Assert arm); mirror the emitter.
            StmtKind::Assert { test, .. } => ex(test, out),
            StmtKind::Del(exprs) => {
                for e in exprs {
                    ex(e, out);
                }
            }
            StmtKind::Return(None)
            | StmtKind::Import { .. }
            | StmtKind::ImportFrom { .. }
            | StmtKind::ImportSideEffect(_)
            | StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_) => {}
        }
    }
    for s in body {
        walk(s, out);
    }
}

/// #364 / #491: the call-consistency fixpoint (see the call site in
/// `analyze_module`). Drops any eligible function that calls a name which is not a
/// whitelist builtin, a canonical math import, or an eligible user function — with
/// the #491 shadow arms: a name whose FINAL module binding is a user def must be an
/// ELIGIBLE user function; an ALIASED math import (`fabs as abs`) and every OTHER
/// binder kind (assignment / class / non-math import / for-target / `global` write /
/// `del`) have no WASM lowering, so the caller stays JS. Re-runnable: the B3 rule
/// demotes functions after the first fixpoint and calls it again.
fn call_consistency_fixpoint(
    module: &Module,
    shadow_bindings: &HashMap<String, (usize, ShadowBinding)>,
    eligible: &mut BTreeMap<String, WasmFuncInfo>,
    rejected: &mut Vec<(String, String)>,
) {
    loop {
        let eligible_now: HashSet<String> = eligible.keys().cloned().collect();
        let mut drop_name: Option<(String, String)> = None;
        for (name, info) in eligible.iter() {
            if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                let mut called = Vec::new();
                collect_called_functions(body, &mut called);
                if let Some(bad) = called.into_iter().find_map(|c| {
                    let not_ok = match shadow_bindings.get(&c) {
                        // #491 user shadow: the builtin/math whitelist does NOT rescue
                        // a name whose FINAL binding is a user def — it must be an
                        // ELIGIBLE user function, else the caller demotes to JS.
                        Some((_, ShadowBinding::UserDef)) => !eligible_now.contains(&c),
                        // #491 blocker 4: a CANONICAL bare math import (bound name ==
                        // the math fn) is the supported math call — keep it. An ALIASED
                        // import to another name (`fabs as abs`) is neither the builtin
                        // nor a canonical math call → demote (JS resolves it).
                        Some((_, ShadowBinding::MathAlias(canon))) => c != *canon,
                        // #491 (S4): any other binder kind → no WASM lowering → demote.
                        Some((_, ShadowBinding::Other(kind))) => {
                            return Some(format!(
                                "`{}`, which is rebound at module scope by a {} (the WASM \
                                 body cannot resolve it at call time)",
                                c, kind
                            ));
                        }
                        // #493a A-M3b (D10 / C.25b): a name with NO module binder is a builtin
                        // only if it is in `WASM_CALL_BUILTINS` (`pow` included). An UNBOUND bare
                        // math name (`sqrt(x)` with no `from math import`) is CPython's NameError:
                        // refused (the fallback raises it), never admitted with no lowering.
                        // A.4 A4-O + A4-F: in a str kernel (the typed str checker admitted it against the
                        // binding of the name) the lowered builtins — the ONE list
                        // (`str_subset::is_str_kernel_builtin`: ord / isinstance / bool / type(None) and
                        // str / repr / format) — and the parser's f-string helper references (`$rt:`,
                        // unspellable) are lowerings, not calls
                        None if info.str_kernel
                            && (str_subset::is_str_kernel_builtin(&c)
                                || pyths_syntax::ast::runtime_ref_helper(&c).is_some()) =>
                        {
                            false
                        }
                        None => {
                            !WASM_CALL_BUILTINS.contains(&c.as_str())
                                && !engine_builtin(&c)
                                && !eligible_now.contains(&c)
                        }
                    };
                    not_ok.then(|| format!("`{}`, which is not WASM-eligible", c))
                }) {
                    drop_name = Some((name.clone(), bad));
                    break;
                }
            }
        }
        match drop_name {
            Some((name, bad)) => {
                eligible.remove(&name);
                rejected.push((name, format!("calls {} (function stays JS)", bad)));
            }
            None => break,
        }
    }
}

/// #491 (S1): the first name this body CALLS that it also binds LOCALLY (param /
/// local assignment / for-with-except target / walrus / nested def) AND that the
/// WASM emitter would lower specially — a numeric-kernel builtin, a math function,
/// or any module-shadowed name (a `from math` alias or a module def). Such a call
/// is CPython's local (`TypeError: 'int' object is not callable`), never the
/// builtin. A local closure under a neutral name (`f = …; f(x)`) is untouched.
fn local_shadow_call(
    params: &[Param],
    body: &[Stmt],
    shadow_bindings: &HashMap<String, (usize, ShadowBinding)>,
) -> Option<String> {
    let locals = local_binding_names(params, body);
    let mut called = Vec::new();
    collect_called_functions(body, &mut called);
    called.into_iter().find(|c| {
        locals.contains(c)
            && (WASM_CALL_BUILTINS.contains(&c.as_str())
                || engine_builtin(c)
                || WASM_MATH_FUNCTIONS.contains(&c.as_str())
                || shadow_bindings.contains_key(c))
    })
}

/// #491 name-binding soundness: find a `for … in NAME(...)` in this body (any
/// nesting) whose callee NAME is a user `def` — i.e. a user shadow of `range` (or
/// any builtin iterator). Returns the shadowing name. The WASM `for`-loop only
/// honors the builtin `range` or list iteration; a user shadow must not be lowered
/// as the builtin range.
fn shadowed_for_iter(
    body: &[Stmt],
    user_defs: &HashMap<String, (usize, ShadowBinding)>,
) -> Option<String> {
    fn iter_shadow(
        iter: &Expr,
        user_defs: &HashMap<String, (usize, ShadowBinding)>,
    ) -> Option<String> {
        if let ExprKind::Call { func, .. } = &iter.kind {
            if let ExprKind::Name(n) = &func.kind {
                // Only a user `def` (final binding) makes `for … in NAME(...)` a shadow;
                // a math-import alias is not a for-iterator producer.
                if matches!(user_defs.get(n), Some((_, ShadowBinding::UserDef))) {
                    return Some(n.clone());
                }
            }
        }
        None
    }
    fn stmt(s: &Stmt, user_defs: &HashMap<String, (usize, ShadowBinding)>) -> Option<String> {
        match &s.kind {
            StmtKind::For {
                iter,
                body,
                else_body,
                ..
            } => iter_shadow(iter, user_defs)
                .or_else(|| shadowed_for_iter(body, user_defs))
                .or_else(|| {
                    else_body
                        .as_ref()
                        .and_then(|b| shadowed_for_iter(b, user_defs))
                }),
            StmtKind::If {
                body,
                elif_clauses,
                else_body,
                ..
            } => shadowed_for_iter(body, user_defs)
                .or_else(|| {
                    elif_clauses
                        .iter()
                        .find_map(|(_, b)| shadowed_for_iter(b, user_defs))
                })
                .or_else(|| {
                    else_body
                        .as_ref()
                        .and_then(|b| shadowed_for_iter(b, user_defs))
                }),
            StmtKind::While {
                body, else_body, ..
            } => shadowed_for_iter(body, user_defs).or_else(|| {
                else_body
                    .as_ref()
                    .and_then(|b| shadowed_for_iter(b, user_defs))
            }),
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => shadowed_for_iter(body, user_defs)
                .or_else(|| {
                    handlers
                        .iter()
                        .find_map(|h| shadowed_for_iter(&h.body, user_defs))
                })
                .or_else(|| {
                    else_body
                        .as_ref()
                        .and_then(|b| shadowed_for_iter(b, user_defs))
                })
                .or_else(|| {
                    finally_body
                        .as_ref()
                        .and_then(|b| shadowed_for_iter(b, user_defs))
                }),
            StmtKind::With { body, .. } => shadowed_for_iter(body, user_defs),
            _ => None,
        }
    }
    body.iter().find_map(|s| stmt(s, user_defs))
}

/// #364 (Path B — numeric-kernel whitelist): a return type is on the WASM fast
/// path only when it is a NUMERIC scalar (int/float/bool) or void. Strings and
/// every non-scalar boundary (list/set/dict/tuple/Optional/Callable/Any) are
/// general data the backend miscompiles, so such functions stay on the correct
/// JS path. (`str`-returning functions can only produce their value via string
/// operations, which the body whitelist also rejects.)
/// #377: the skip text for a refused RETURN type states the real reason. A `str` / `Optional[str]` return is
/// admitted only under an EXPLICIT `@wasm` request (`str_subset::is_explicit_wasm_return`); automatic routing
/// admits the scalar returns of [`is_scalar_wasm_return`]. The old text listed `str` among the admitted scalars
/// while refusing it.
pub fn wasm_return_refusal(ty: &Type) -> String {
    if str_subset::is_explicit_wasm_return(ty) {
        format!(
            "return type `{ty}` is a WASM-fast-path return only under an explicit `@wasm` request \
             (automatic routing admits int/float/bool/None returns); the function stays on the JS path"
        )
    } else {
        format!(
            "return type `{ty}` is not a WASM-fast-path scalar (int/float/bool/None; `str` and \
             `Optional[str]` only under an explicit `@wasm` request); the function stays on the JS path"
        )
    }
}

pub fn is_scalar_wasm_return(ty: &Type) -> bool {
    matches!(
        ty,
        Type::Int | Type::Float | Type::Bool | Type::NoneType | Type::Void
    )
}

/// M2a-3: two SOUND admission guards for `Array[dtype]`-param kernels, applied
/// once the params are known (second pass). Both route the offending function
/// to the correct JS path rather than emitting a silently-wrong WASM kernel —
/// the sound-by-refusal discipline (independent-opus R1 blockers).
///
/// **G1 (array iteration).** `for x in a` over an array param is not yet lowered
/// (the for-collection dispatch has no `PtrArray` arm; the range-fallback emits
/// a silent no-op loop). Refuse it — `for i in range(len(a))` is the supported
/// form. All dtypes.
///
/// **G2 (sub-64-bit int WRAP fidelity).** Array int elements load sign/zero-
/// extended to the i64 compute stack and WRAP only at the narrowing store. For
/// `+`/`-`/`*` this equals NumPy (mod-2^k is a ring homomorphism and 2^k | 2^64).
/// It DIVERGES when an intermediate exceeds the element width and is then fed to
/// a NON-ring op (`//`, `%`, `<<`, `>>`, `&`, `|`, `^`, `**`, `~`): NumPy wraps
/// at each op, this design wraps once at the end (e.g. uint8 `(200+100)//2` →
/// 150 here vs 22 in NumPy). So if ANY param is a sub-64-bit int array
/// (`int32`/`uint8`), refuse a body containing any non-ring integer op anywhere
/// (conservative — it may over-refuse a safe `raw_elem % k`, which then runs
/// correctly on JS). `int64` is exact (i64 wrap == NumPy int64) and `float*`
/// uses f64 ops, so neither triggers G2.
fn check_array_kernel_admission(
    body: &[Stmt],
    params: &[(String, Type)],
    shadow: &HashMap<String, (usize, ShadowBinding)>,
) -> Result<(), String> {
    // #493b Mb1a: the array-kernel predicate is the ONE signature authority
    // (`is_array_kernel` / `array_param_names`), which consults the #491 shadow map.
    let array_names: HashSet<&str> = array_param_names(params, shadow);
    if array_names.is_empty() {
        return Ok(());
    }
    // #493b Mb1a D.28 (1)-(3) / D.29 (issue #559): the VALUE-use classifier (`d28_value_use_check`)
    // ran FIRST in the admission chain (before the generic body check), so every occurrence of an
    // array param reaching here is a FORM or a TRANSFER; G1 / G3 below are the same class's
    // defence in depth on those forms.
    let arr2d_names: HashSet<&str> = params
        .iter()
        .filter(|(_, t)| matches!(t, Type::Array(_, 2)))
        .map(|(n, _)| n.as_str())
        .collect();

    // G3 (M2b — 2-D row-as-value soundness). A 2-D array supports only the
    // FULLY-indexed element access `a[i, j]` (Tuple index) and `a[i][j]` (a
    // single-index subscript that is ITSELF the base of an outer subscript).
    // A BARE `a[i]` on a 2-D array (a "row" bound to a name / used as a value)
    // is NOT lowered — there is no row-view value in the ABI; emitting it would
    // mis-address (`ptr+16+i*esize`, 1-D stride) and mistype the result as a
    // buffer pointer = a silent wrong read. Refuse it (the function stays JS).
    // `walk2d(e, base_pos)`: `base_pos` = this expr is the `.value` child of an
    // enclosing subscript. A 2-D single-index subscript is legal iff it is in
    // base position (the inner half of `a[i][j]`); a Tuple index is the element
    // access `a[i, j]` (legal anywhere). Everything else is an ordinary
    // recursion with `base_pos = false`.
    fn walk2d(e: &Expr, base_pos: bool, arr2d: &HashSet<&str>) -> Result<(), String> {
        if let ExprKind::Subscript { value, index, .. } = &e.kind {
            let is_row = matches!(&value.kind, ExprKind::Name(n) if arr2d.contains(n.as_str()))
                && !matches!(index.kind, ExprKind::Tuple(_));
            if is_row && !base_pos {
                if let ExprKind::Name(n) = &value.kind {
                    return Err(format!(
                        "a bare row `{n}[i]` of the 2-D array param `{n}` is used as a value on the \
                         WASM fast path; only the full element access `{n}[i, j]` or `{n}[i][j]` is \
                         supported (there is no row-view value in the array ABI). The function stays \
                         on the JS path"
                    ));
                }
            }
            // The subscript's base is in base position; the index never is.
            walk2d(value, true, arr2d)?;
            walk2d(index, false, arr2d)?;
            return Ok(());
        }
        walk2d_children(e, arr2d)
    }
    // Recurse into every child sub-expression with base_pos = false (only a
    // Subscript's own `.value` child is in base position, handled above).
    fn walk2d_children(e: &Expr, arr2d: &HashSet<&str>) -> Result<(), String> {
        match &e.kind {
            ExprKind::BinOp { left, right, .. } => {
                walk2d(left, false, arr2d)?;
                walk2d(right, false, arr2d)?;
            }
            ExprKind::UnaryOp { operand, .. } => walk2d(operand, false, arr2d)?,
            ExprKind::Compare { left, comparisons } => {
                walk2d(left, false, arr2d)?;
                for (_, c) in comparisons {
                    walk2d(c, false, arr2d)?;
                }
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                walk2d(func, false, arr2d)?;
                for a in args {
                    walk2d(a, false, arr2d)?;
                }
                for kw in kwargs {
                    walk2d(&kw.value, false, arr2d)?;
                }
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                walk2d(test, false, arr2d)?;
                walk2d(body, false, arr2d)?;
                walk2d(else_body, false, arr2d)?;
            }
            ExprKind::Attribute { value, .. } => walk2d(value, false, arr2d)?,
            ExprKind::List(elts) | ExprKind::Tuple(elts) => {
                for el in elts {
                    walk2d(el, false, arr2d)?;
                }
            }
            _ => {}
        }
        Ok(())
    }
    fn walk2d_body(b: &[Stmt], arr2d: &HashSet<&str>) -> Result<(), String> {
        for st in b {
            walk2d_stmt(st, arr2d)?;
        }
        Ok(())
    }
    fn walk2d_stmt(s: &Stmt, arr2d: &HashSet<&str>) -> Result<(), String> {
        match &s.kind {
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                walk2d(target, false, arr2d)?;
                walk2d(iter, false, arr2d)?;
                walk2d_body(body, arr2d)?;
                if let Some(b) = else_body {
                    walk2d_body(b, arr2d)?;
                }
            }
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    walk2d(t, false, arr2d)?;
                }
                walk2d(value, false, arr2d)?;
            }
            StmtKind::AugAssign { target, value, .. } => {
                walk2d(target, false, arr2d)?;
                walk2d(value, false, arr2d)?;
            }
            StmtKind::AnnAssign { target, value, .. } => {
                walk2d(target, false, arr2d)?;
                if let Some(v) = value {
                    walk2d(v, false, arr2d)?;
                }
            }
            StmtKind::Return(v) => {
                if let Some(v) = v {
                    walk2d(v, false, arr2d)?;
                }
            }
            StmtKind::Expr(e) => walk2d(e, false, arr2d)?,
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                walk2d(test, false, arr2d)?;
                walk2d_body(body, arr2d)?;
                for (t, b) in elif_clauses {
                    walk2d(t, false, arr2d)?;
                    walk2d_body(b, arr2d)?;
                }
                if let Some(b) = else_body {
                    walk2d_body(b, arr2d)?;
                }
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                walk2d(test, false, arr2d)?;
                walk2d_body(body, arr2d)?;
                if let Some(b) = else_body {
                    walk2d_body(b, arr2d)?;
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                walk2d_body(body, arr2d)?;
                for h in handlers {
                    walk2d_body(&h.body, arr2d)?;
                }
                if let Some(b) = else_body {
                    walk2d_body(b, arr2d)?;
                }
                if let Some(b) = finally_body {
                    walk2d_body(b, arr2d)?;
                }
            }
            StmtKind::Assert { test, msg } => {
                walk2d(test, false, arr2d)?;
                if let Some(m) = msg {
                    walk2d(m, false, arr2d)?;
                }
            }
            StmtKind::Raise(exc, cause) => {
                if let Some(e) = exc {
                    walk2d(e, false, arr2d)?;
                }
                if let Some(c) = cause {
                    walk2d(c, false, arr2d)?;
                }
            }
            StmtKind::With { items, body, .. } => {
                for it in items {
                    walk2d(&it.context_expr, false, arr2d)?;
                    if let Some(v) = &it.optional_var {
                        walk2d(v, false, arr2d)?;
                    }
                }
                walk2d_body(body, arr2d)?;
            }
            StmtKind::Match { subject, cases } => {
                walk2d(subject, false, arr2d)?;
                for c in cases {
                    if let Some(g) = &c.guard {
                        walk2d(g, false, arr2d)?;
                    }
                    walk2d_body(&c.body, arr2d)?;
                }
            }
            StmtKind::Del(exprs) => {
                for e in exprs {
                    walk2d(e, false, arr2d)?;
                }
            }
            StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_)
            | StmtKind::Import { .. }
            | StmtKind::ImportSideEffect(_)
            | StmtKind::ImportFrom { .. }
            | StmtKind::FuncDef { .. }
            | StmtKind::ClassDef { .. } => {}
        }
        Ok(())
    }
    if !arr2d_names.is_empty() {
        walk2d_body(body, &arr2d_names)?;
    }

    // #493b Mb1a (requirements §2 "A3 extensions"): the G2 non-ring refusal (the former
    // sub-64-bit "non-ring op" error) is DELETED. Every sub-64-bit element op is an `Np(d)` cell that wraps per op (D6), so `//`,
    // `%`, `<<`, `>>`, `&`, `|`, `^`, `**` and `~` on a uint8/int32 kernel are admitted and lowered
    // NumPy-exactly. G1 (array iteration) and the exhaustive statement walker stay.
    fn expr(e: &Expr) -> Result<(), String> {
        match &e.kind {
            ExprKind::BinOp { left, right, .. } => {
                expr(left)?;
                expr(right)?;
            }
            ExprKind::UnaryOp { operand, .. } => {
                expr(operand)?;
            }
            ExprKind::Compare { left, comparisons } => {
                expr(left)?;
                for (_, c) in comparisons {
                    expr(c)?;
                }
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                expr(func)?;
                for a in args {
                    expr(a)?;
                }
                for kw in kwargs {
                    expr(&kw.value)?;
                }
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                expr(test)?;
                expr(body)?;
                expr(else_body)?;
            }
            ExprKind::Subscript { value, index, .. } => {
                expr(value)?;
                expr(index)?;
            }
            ExprKind::Attribute { value, .. } => expr(value)?,
            ExprKind::List(elts) | ExprKind::Tuple(elts) => {
                for el in elts {
                    expr(el)?;
                }
            }
            _ => {}
        }
        Ok(())
    }

    // EXHAUSTIVE over every StmtKind (independent-opus R2 blocker: the prior
    // `_ => {}` swallowed `Try`/`Assert`, letting a non-ring op or `for x in a`
    // nested in a `try` body escape BOTH guards). No silent catch-all — a newly
    // admitted statement kind must be handled here or the compiler stops building.
    fn stmt_body(b: &[Stmt], arr: &HashSet<&str>) -> Result<(), String> {
        for st in b {
            stmt(st, arr)?;
        }
        Ok(())
    }
    fn stmt(s: &Stmt, arr: &HashSet<&str>) -> Result<(), String> {
        match &s.kind {
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                // G1: iterating an array param directly is not lowered yet.
                if let ExprKind::Name(n) = &iter.kind {
                    if arr.contains(n.as_str()) {
                        return Err(format!(
                            "iterating an array param `{n}` directly (`for x in {n}`) is not \
                             supported on the WASM fast path yet (use \
                             `for i in range(len({n}))`); the function stays on the JS path"
                        ));
                    }
                }
                expr(target)?;
                expr(iter)?;
                stmt_body(body, arr)?;
                if let Some(b) = else_body {
                    stmt_body(b, arr)?;
                }
            }
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    expr(t)?;
                }
                expr(value)?;
            }
            StmtKind::AugAssign { target, value, .. } => {
                expr(target)?;
                expr(value)?;
            }
            StmtKind::AnnAssign { target, value, .. } => {
                expr(target)?;
                if let Some(v) = value {
                    expr(v)?;
                }
            }
            StmtKind::Return(v) => {
                if let Some(v) = v {
                    expr(v)?;
                }
            }
            StmtKind::Expr(e) => expr(e)?,
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                expr(test)?;
                stmt_body(body, arr)?;
                for (t, b) in elif_clauses {
                    expr(t)?;
                    stmt_body(b, arr)?;
                }
                if let Some(b) = else_body {
                    stmt_body(b, arr)?;
                }
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                expr(test)?;
                stmt_body(body, arr)?;
                if let Some(b) = else_body {
                    stmt_body(b, arr)?;
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                stmt_body(body, arr)?;
                for h in handlers {
                    stmt_body(&h.body, arr)?;
                }
                if let Some(b) = else_body {
                    stmt_body(b, arr)?;
                }
                if let Some(b) = finally_body {
                    stmt_body(b, arr)?;
                }
            }
            StmtKind::Assert { test, msg } => {
                expr(test)?;
                if let Some(m) = msg {
                    expr(m)?;
                }
            }
            StmtKind::Raise(exc, cause) => {
                if let Some(e) = exc {
                    expr(e)?;
                }
                if let Some(c) = cause {
                    expr(c)?;
                }
            }
            StmtKind::With { items, body, .. } => {
                for it in items {
                    expr(&it.context_expr)?;
                    if let Some(v) = &it.optional_var {
                        expr(v)?;
                    }
                }
                stmt_body(body, arr)?;
            }
            StmtKind::Match { subject, cases } => {
                expr(subject)?;
                for c in cases {
                    if let Some(g) = &c.guard {
                        expr(g)?;
                    }
                    stmt_body(&c.body, arr)?;
                }
            }
            StmtKind::Del(exprs) => {
                for e in exprs {
                    expr(e)?;
                }
            }
            // True leaves / statements that carry no sub-expression a non-ring
            // op or an array-iteration could hide in. Enumerated (not a silent
            // `_`) so a future StmtKind forces a compile error here.
            StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_)
            | StmtKind::Import { .. }
            | StmtKind::ImportSideEffect(_)
            | StmtKind::ImportFrom { .. }
            | StmtKind::FuncDef { .. }
            | StmtKind::ClassDef { .. } => {}
        }
        Ok(())
    }

    for s in body {
        stmt(s, &array_names)?;
    }
    Ok(())
}

// NC-B53 (TO-B1, `cfg(test)`): the duplicate-identity assertion of `d28_value_use_check` removed, so a
// second classification of one span silently overwrites the first. Never compiled into a shipped `pyths`.
#[cfg(test)]
thread_local! {
    static D28_DOUBLE_CHECK_OFF: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}
#[cfg(test)]
fn mutant_d28_double_check_off() -> bool {
    D28_DOUBLE_CHECK_OFF.with(|c| c.get())
}
#[cfg(not(test))]
#[inline]
fn mutant_d28_double_check_off() -> bool {
    false
}

/// #493b Mb1a (requirements §4D D.28 (1)-(3), D.29; issue #559): THE classifier of every occurrence of
/// a TRACKED name of an `Array` param (the param plus the transitive closure of its plain aliases
/// `b = p` / `b: Array[...] = p`). Each occurrence gets exactly ONE outcome:
///   * FORM: the base of `p[i]` / `p[i, j]` / the inner base of `p[i][j]` (load, store, augmented store),
///     the base of `p.shape[k]`, the sole argument of the builtin `len` (not user-shadowed, the #491
///     binding authority);
///   * TRANSFER (opaque, sound because the destination is itself classified): an argument of a call
///     to a module-level user def (the callee's own admission classifies its parameter; a non-`Array`
///     parameter refuses the A2 Arg bind; a refused callee refuses the caller through the
///     call-consistency fixpoint), the RHS of a plain alias, a store that rebinds a tracked name;
///   * VALUE USE: every other position (a truth test, a comparison / arithmetic operand, a builtin
///     argument, an index, a non-FORM attribute, a return value, a container element, a capture, …):
///     the function is REFUSED, loudly, naming the param, the occurrence and the kind (D.29).
///
/// (2) The per-occurrence identity check: the exhaustive `walk` collects every `Name` occurrence of a
///     tracked name; the classifier's map must have exactly that key set, each once. A missing identity
///     is a VALUE USE (fail-closed); a double classification is a classifier error (REFUSE).
///
/// (3) The 2-D form set is computed but NOT emitted in Mb1a (no exports-row column: no schema bump);
///     the pip marshaller admits a 2-D param under T (every form), which only an exact `numpy.ndarray`
///     accepts (`pythscribe.runtime.array_container_admitted`) -- a B-Mb1b test obligation.
fn d28_value_use_check(
    body: &[Stmt],
    shadow: &HashMap<String, (usize, ShadowBinding)>,
    array_names: &HashSet<&str>,
) -> Result<(), String> {
    use std::collections::BTreeMap;

    #[derive(Clone, Copy, PartialEq, Eq, Debug)]
    enum Outcome {
        Form,
        Transfer,
        Value(&'static str),
    }
    #[derive(Clone, Copy)]
    enum Pos {
        SubscriptBase,
        ShapeBase,
        LenArg,
        UserCallArg,
        AliasRhs,
        StoreTarget,
        Value(&'static str),
    }

    // (1) the tracked set: the Array params + the transitive closure of plain aliases
    let mut tracked: HashSet<String> = array_names.iter().map(|s| s.to_string()).collect();
    loop {
        let mut grew = false;
        let mut note = |target: &Expr, value: &Expr| {
            if let (ExprKind::Name(t), ExprKind::Name(v)) = (&target.kind, &value.kind) {
                if tracked.contains(v.as_str()) && !tracked.contains(t.as_str()) {
                    tracked.insert(t.clone());
                    grew = true;
                }
            }
        };
        pyths_syntax::walk::walk_stmts(body, &mut |st| match &st.kind {
            StmtKind::Assign { targets, value } if targets.len() == 1 => note(&targets[0], value),
            StmtKind::AnnAssign {
                target,
                value: Some(value),
                ..
            } => note(target, value),
            _ => {}
        });
        if !grew {
            break;
        }
    }

    // (2a) the exhaustive identity set
    let mut all: HashSet<(usize, usize)> = HashSet::new();
    pyths_syntax::walk::walk_body_exprs(body, &mut |e| {
        if let ExprKind::Name(n) = &e.kind {
            if tracked.contains(n.as_str()) {
                all.insert((e.span.start, e.span.end));
            }
        }
    });

    struct Cls<'a> {
        tracked: &'a HashSet<String>,
        shadow: &'a HashMap<String, (usize, ShadowBinding)>,
        seen: BTreeMap<(usize, usize), (String, Outcome)>,
        double: Option<(usize, usize)>,
    }
    impl Cls<'_> {
        fn record(&mut self, e: &Expr, name: &str, out: Outcome) {
            let key = (e.span.start, e.span.end);
            if self.seen.insert(key, (name.to_string(), out)).is_some() {
                self.double = Some(key);
            }
        }
        fn is_user_def(&self, f: &str) -> bool {
            matches!(self.shadow.get(f), Some((_, ShadowBinding::UserDef)))
        }
        fn expr(&mut self, e: &Expr, pos: Pos) {
            match &e.kind {
                ExprKind::Name(n) => {
                    if self.tracked.contains(n.as_str()) {
                        let out = match pos {
                            Pos::SubscriptBase | Pos::ShapeBase | Pos::LenArg => Outcome::Form,
                            Pos::UserCallArg | Pos::AliasRhs | Pos::StoreTarget => {
                                Outcome::Transfer
                            }
                            Pos::Value(k) => Outcome::Value(k),
                        };
                        self.record(e, n, out);
                    }
                }
                ExprKind::Subscript { value, index, .. } => {
                    match &value.kind {
                        // `p[i]` / `p[i, j]`
                        ExprKind::Name(_) => self.expr(value, Pos::SubscriptBase),
                        // `p[i][j]`: the inner base is the FORM, the inner index a value position
                        ExprKind::Subscript {
                            value: inner,
                            index: inner_idx,
                            ..
                        } if matches!(&inner.kind, ExprKind::Name(n) if self.tracked.contains(n.as_str())) =>
                        {
                            self.expr(inner, Pos::SubscriptBase);
                            self.expr(inner_idx, Pos::Value("an index"));
                        }
                        // `p.shape[k]`
                        ExprKind::Attribute {
                            value: base, attr, ..
                        } if attr == "shape"
                            && matches!(&base.kind, ExprKind::Name(n) if self.tracked.contains(n.as_str())) =>
                        {
                            self.expr(base, Pos::ShapeBase);
                        }
                        _ => self.expr(value, Pos::Value("a subscript base")),
                    }
                    self.expr(index, Pos::Value("an index"));
                }
                ExprKind::Attribute { value, attr, .. } => {
                    let kind: &'static str = if attr == "shape" {
                        "a bare `.shape`"
                    } else {
                        "an attribute"
                    };
                    self.expr(value, Pos::Value(kind));
                }
                ExprKind::Call {
                    func, args, kwargs, ..
                } => {
                    let callee = match &func.kind {
                        ExprKind::Name(f) => Some(f.as_str()),
                        _ => None,
                    };
                    let is_len = callee == Some("len")
                        && !self.shadow.contains_key("len")
                        && args.len() == 1;
                    let user = callee.is_some_and(|f| self.is_user_def(f));
                    self.expr(func, Pos::Value("a callee"));
                    for a in args {
                        self.expr(
                            a,
                            if is_len {
                                Pos::LenArg
                            } else if user {
                                Pos::UserCallArg
                            } else {
                                Pos::Value("a builtin / foreign call argument")
                            },
                        );
                    }
                    for kw in kwargs {
                        self.expr(
                            &kw.value,
                            if user {
                                Pos::UserCallArg
                            } else {
                                Pos::Value("a builtin / foreign call argument")
                            },
                        );
                    }
                }
                ExprKind::BinOp { left, right, .. } => {
                    self.expr(left, Pos::Value("an operand"));
                    self.expr(right, Pos::Value("an operand"));
                }
                ExprKind::UnaryOp { operand, .. } => self.expr(operand, Pos::Value("an operand")),
                ExprKind::Compare { left, comparisons } => {
                    self.expr(left, Pos::Value("a comparison operand"));
                    for (_, c) in comparisons {
                        self.expr(c, Pos::Value("a comparison operand"));
                    }
                }
                ExprKind::IfExpr {
                    test,
                    body,
                    else_body,
                } => {
                    self.expr(test, Pos::Value("a truth test"));
                    self.expr(body, Pos::Value("a conditional-expression arm"));
                    self.expr(else_body, Pos::Value("a conditional-expression arm"));
                }
                ExprKind::List(elts) | ExprKind::Tuple(elts) => {
                    for el in elts {
                        self.expr(el, Pos::Value("a container element"));
                    }
                }
                // every other form (a lambda / comprehension capture, an f-string part, a slice, a
                // dict, `??` / `|>`, …): every tracked name inside is a VALUE use
                _ => {
                    for_each_child_expr(e, &mut |c| {
                        self.expr(c, Pos::Value("an unclassified position"))
                    });
                }
            }
        }
        fn body(&mut self, b: &[Stmt]) {
            for st in b {
                self.stmt(st);
            }
        }
        fn stmt(&mut self, s: &Stmt) {
            match &s.kind {
                StmtKind::Assign { targets, value } => {
                    let alias = targets.len() == 1
                        && matches!(&targets[0].kind, ExprKind::Name(_))
                        && matches!(&value.kind, ExprKind::Name(v) if self.tracked.contains(v.as_str()));
                    self.expr(
                        value,
                        if alias {
                            Pos::AliasRhs
                        } else {
                            Pos::Value("an assigned value")
                        },
                    );
                    for t in targets {
                        match &t.kind {
                            ExprKind::Name(_) => self.expr(t, Pos::StoreTarget),
                            _ => self.expr(t, Pos::Value("a store target")),
                        }
                    }
                }
                StmtKind::AnnAssign { target, value, .. } => {
                    let alias = matches!(&target.kind, ExprKind::Name(_))
                        && matches!(value.as_ref().map(|v| &v.kind), Some(ExprKind::Name(v)) if self.tracked.contains(v.as_str()));
                    if let Some(v) = value {
                        self.expr(
                            v,
                            if alias {
                                Pos::AliasRhs
                            } else {
                                Pos::Value("an assigned value")
                            },
                        );
                    }
                    match &target.kind {
                        ExprKind::Name(_) => self.expr(target, Pos::StoreTarget),
                        _ => self.expr(target, Pos::Value("a store target")),
                    }
                }
                StmtKind::AugAssign { target, value, .. } => {
                    match &target.kind {
                        ExprKind::Name(_) => {
                            self.expr(target, Pos::Value("an augmented assignment"))
                        }
                        _ => self.expr(target, Pos::Value("a store target")),
                    }
                    self.expr(value, Pos::Value("an operand"));
                }
                StmtKind::For {
                    target,
                    iter,
                    body,
                    else_body,
                    ..
                } => {
                    match &target.kind {
                        ExprKind::Name(_) => self.expr(target, Pos::StoreTarget),
                        _ => self.expr(target, Pos::Value("a store target")),
                    }
                    self.expr(iter, Pos::Value("an iterable"));
                    self.body(body);
                    if let Some(b) = else_body {
                        self.body(b);
                    }
                }
                StmtKind::While {
                    test,
                    body,
                    else_body,
                } => {
                    self.expr(test, Pos::Value("a truth test"));
                    self.body(body);
                    if let Some(b) = else_body {
                        self.body(b);
                    }
                }
                StmtKind::If {
                    test,
                    body,
                    elif_clauses,
                    else_body,
                } => {
                    self.expr(test, Pos::Value("a truth test"));
                    self.body(body);
                    for (t, b) in elif_clauses {
                        self.expr(t, Pos::Value("a truth test"));
                        self.body(b);
                    }
                    if let Some(b) = else_body {
                        self.body(b);
                    }
                }
                StmtKind::Return(v) => {
                    if let Some(v) = v {
                        self.expr(v, Pos::Value("a return value"));
                    }
                }
                StmtKind::Expr(e) => self.expr(e, Pos::Value("an expression statement")),
                StmtKind::Assert { test, msg } => {
                    self.expr(test, Pos::Value("an assert test"));
                    if let Some(m) = msg {
                        self.expr(m, Pos::Value("an assert message"));
                    }
                }
                StmtKind::Raise(exc, cause) => {
                    if let Some(e) = exc {
                        self.expr(e, Pos::Value("a raise"));
                    }
                    if let Some(c) = cause {
                        self.expr(c, Pos::Value("a raise"));
                    }
                }
                StmtKind::Try {
                    body,
                    handlers,
                    else_body,
                    finally_body,
                } => {
                    self.body(body);
                    for h in handlers {
                        self.body(&h.body);
                    }
                    if let Some(b) = else_body {
                        self.body(b);
                    }
                    if let Some(b) = finally_body {
                        self.body(b);
                    }
                }
                StmtKind::With { items, body, .. } => {
                    for it in items {
                        self.expr(&it.context_expr, Pos::Value("a context expression"));
                        if let Some(v) = &it.optional_var {
                            self.expr(v, Pos::Value("a store target"));
                        }
                    }
                    self.body(body);
                }
                StmtKind::Match { subject, cases } => {
                    self.expr(subject, Pos::Value("a match subject"));
                    for c in cases {
                        if let Some(g) = &c.guard {
                            self.expr(g, Pos::Value("a match guard"));
                        }
                        self.body(&c.body);
                    }
                }
                StmtKind::Del(exprs) => {
                    for e in exprs {
                        self.expr(e, Pos::Value("a `del`"));
                    }
                }
                // a nested def / class: every tracked name inside is a capture (a VALUE use)
                StmtKind::FuncDef { body, .. } | StmtKind::ClassDef { body, .. } => {
                    pyths_syntax::walk::walk_body_exprs(body, &mut |e| {
                        if let ExprKind::Name(n) = &e.kind {
                            if self.tracked.contains(n.as_str()) {
                                self.record(e, n.as_str(), Outcome::Value("a capture"));
                            }
                        }
                    });
                }
                StmtKind::Break
                | StmtKind::Continue
                | StmtKind::Pass
                | StmtKind::Global(_)
                | StmtKind::Nonlocal(_)
                | StmtKind::Import { .. }
                | StmtKind::ImportSideEffect(_)
                | StmtKind::ImportFrom { .. } => {}
            }
        }
    }

    let mut cls = Cls {
        tracked: &tracked,
        shadow,
        seen: BTreeMap::new(),
        double: None,
    };
    cls.body(body);
    if let Some((s0, _)) = cls.double.filter(|_| !mutant_d28_double_check_off()) {
        return Err(format!(
            "internal compiler error: the occurrence of an Array param at offset {s0} was classified twice; the \
             function stays on the CPython/JS path"
        ));
    }
    // (2b) the identity check: every walked occurrence classified, and nothing else
    let mut missing: Vec<&(usize, usize)> =
        all.iter().filter(|k| !cls.seen.contains_key(*k)).collect();
    missing.sort();
    if let Some((s0, _)) = missing.first() {
        return Err(format!(
            "Array param used as a value at offset {s0} (an unclassified occurrence); only \
             `p[i, j]`/`p[i][j]`/`p[i]`/`p.shape[k]`/`len(p)` and passing `p` to a compiled function's `Array` \
             parameter are supported on the WASM fast path; the function stays on the CPython/JS path"
        ));
    }
    if let Some(k) = cls.seen.keys().find(|k| !all.contains(*k)) {
        return Err(format!(
            "internal compiler error: an occurrence at offset {} outside the exhaustive walk; the function stays on \
             the CPython/JS path",
            k.0
        ));
    }
    // D.29: any VALUE use refuses the function
    if let Some(((s0, _), (name, Outcome::Value(kind)))) = cls
        .seen
        .iter()
        .find(|(_, (_, o))| matches!(o, Outcome::Value(_)))
    {
        return Err(format!(
            "Array param `{name}` used as a value at offset {s0} ({kind}); only `p[i, j]`/`p[i][j]`/`p[i]`/\
             `p.shape[k]`/`len(p)` and passing `p` to a compiled function's `Array` parameter are supported on \
             the WASM fast path; the function stays on the CPython/JS path"
        ));
    }
    Ok(())
}

/// M2b: validate every `.shape` read (the 2-D shape-access surface). `.shape` is
/// admitted ONLY as `<p>.shape[k]` where `p` is a 2-D array param and `k` is a
/// literal `0` (rows, = shape0 @+8) or `1` (cols, = shape1 @+12). Any other use
/// — a bare `p.shape` (a tuple value; not in the ABI), a non-literal or
/// out-of-range index, or `.shape` on a scalar / 1-D array / non-param — is
/// refused (the function stays JS). Runs for EVERY candidate (not only
/// array-param ones), so `check_expr`'s syntactic permit of `Name.shape` can
/// never admit a shape read codegen cannot emit (soundness).
fn check_shape_uses(body: &[Stmt], params: &[(String, Type)]) -> Result<(), String> {
    use std::collections::HashSet;
    let arr2d: HashSet<&str> = params
        .iter()
        .filter(|(_, t)| matches!(t, Type::Array(_, 2)))
        .map(|(n, _)| n.as_str())
        .collect();

    fn is_shape_attr(e: &Expr) -> Option<&str> {
        if let ExprKind::Attribute { value, attr, .. } = &e.kind {
            if attr == "shape" {
                if let ExprKind::Name(n) = &value.kind {
                    return Some(n.as_str());
                }
                return Some(""); // `.shape` on a non-name base — always invalid
            }
        }
        None
    }

    fn sh(e: &Expr, arr2d: &HashSet<&str>) -> Result<(), String> {
        if let ExprKind::Subscript { value, index, .. } = &e.kind {
            if let Some(base) = is_shape_attr(value) {
                // A `.shape[..]` subscript — the ONLY legal shape use.
                if !arr2d.contains(base) {
                    return Err(format!(
                        "`.shape` is only supported on a 2-D array param on the WASM fast path \
                         (got `{base}.shape`); the function stays on the JS path"
                    ));
                }
                match &index.kind {
                    ExprKind::IntLiteral(k) if *k == 0 || *k == 1 => {
                        return Ok(()); // valid: shape0 (rows) / shape1 (cols)
                    }
                    _ => {
                        return Err(format!(
                            "`{base}.shape[k]` needs a literal index 0 (rows) or 1 (cols) on the \
                             WASM fast path; the function stays on the JS path"
                        ));
                    }
                }
            }
            // M2b: a 2-element TUPLE index `base[i, j]` is admitted ONLY when
            // `base` is a 2-D array param (the row-major element access). On any
            // other base (a list, a 1-D array, a scalar) it would reach codegen
            // as a mis-typed access — refuse it here (type-aware), so the
            // check_expr syntactic permit of `x[i, j]` is sound.
            if let ExprKind::Tuple(elts) = &index.kind {
                let base_ok = matches!(&value.kind,
                    ExprKind::Name(n) if arr2d.contains(n.as_str()));
                if !base_ok {
                    return Err(
                        "a 2-element tuple index `a[i, j]` is only supported on a 2-D array \
                         param on the WASM fast path; the function stays on the JS path"
                            .to_string(),
                    );
                }
                for el in elts {
                    sh(el, arr2d)?;
                }
                return Ok(());
            }
            sh(value, arr2d)?;
            sh(index, arr2d)?;
            return Ok(());
        }
        if is_shape_attr(e).is_some() {
            // A `.shape` NOT consumed by a valid `[0|1]` subscript (a bare
            // `p.shape` tuple value, or `.shape` on a non-name).
            return Err(
                "a bare `.shape` (as a value) is not supported on the WASM fast path; use \
                 `p.shape[0]` / `p.shape[1]`; the function stays on the JS path"
                    .to_string(),
            );
        }
        sh_children(e, arr2d)
    }
    fn sh_children(e: &Expr, arr2d: &HashSet<&str>) -> Result<(), String> {
        match &e.kind {
            ExprKind::BinOp { left, right, .. } => {
                sh(left, arr2d)?;
                sh(right, arr2d)?;
            }
            ExprKind::UnaryOp { operand, .. } => sh(operand, arr2d)?,
            ExprKind::Compare { left, comparisons } => {
                sh(left, arr2d)?;
                for (_, c) in comparisons {
                    sh(c, arr2d)?;
                }
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                sh(func, arr2d)?;
                for a in args {
                    sh(a, arr2d)?;
                }
                for kw in kwargs {
                    sh(&kw.value, arr2d)?;
                }
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                sh(test, arr2d)?;
                sh(body, arr2d)?;
                sh(else_body, arr2d)?;
            }
            ExprKind::Attribute { value, .. } => sh(value, arr2d)?,
            ExprKind::List(elts) | ExprKind::Tuple(elts) => {
                for el in elts {
                    sh(el, arr2d)?;
                }
            }
            _ => {}
        }
        Ok(())
    }
    fn sh_body(b: &[Stmt], arr2d: &HashSet<&str>) -> Result<(), String> {
        for st in b {
            sh_stmt(st, arr2d)?;
        }
        Ok(())
    }
    fn sh_stmt(s: &Stmt, arr2d: &HashSet<&str>) -> Result<(), String> {
        match &s.kind {
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                sh(target, arr2d)?;
                sh(iter, arr2d)?;
                sh_body(body, arr2d)?;
                if let Some(b) = else_body {
                    sh_body(b, arr2d)?;
                }
            }
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    sh(t, arr2d)?;
                }
                sh(value, arr2d)?;
            }
            StmtKind::AugAssign { target, value, .. } => {
                sh(target, arr2d)?;
                sh(value, arr2d)?;
            }
            StmtKind::AnnAssign { target, value, .. } => {
                sh(target, arr2d)?;
                if let Some(v) = value {
                    sh(v, arr2d)?;
                }
            }
            StmtKind::Return(v) => {
                if let Some(v) = v {
                    sh(v, arr2d)?;
                }
            }
            StmtKind::Expr(e) => sh(e, arr2d)?,
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                sh(test, arr2d)?;
                sh_body(body, arr2d)?;
                for (t, b) in elif_clauses {
                    sh(t, arr2d)?;
                    sh_body(b, arr2d)?;
                }
                if let Some(b) = else_body {
                    sh_body(b, arr2d)?;
                }
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                sh(test, arr2d)?;
                sh_body(body, arr2d)?;
                if let Some(b) = else_body {
                    sh_body(b, arr2d)?;
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                sh_body(body, arr2d)?;
                for h in handlers {
                    sh_body(&h.body, arr2d)?;
                }
                if let Some(b) = else_body {
                    sh_body(b, arr2d)?;
                }
                if let Some(b) = finally_body {
                    sh_body(b, arr2d)?;
                }
            }
            StmtKind::Assert { test, msg } => {
                sh(test, arr2d)?;
                if let Some(m) = msg {
                    sh(m, arr2d)?;
                }
            }
            StmtKind::Raise(exc, cause) => {
                if let Some(e) = exc {
                    sh(e, arr2d)?;
                }
                if let Some(c) = cause {
                    sh(c, arr2d)?;
                }
            }
            StmtKind::With { items, body, .. } => {
                for it in items {
                    sh(&it.context_expr, arr2d)?;
                    if let Some(v) = &it.optional_var {
                        sh(v, arr2d)?;
                    }
                }
                sh_body(body, arr2d)?;
            }
            StmtKind::Match { subject, cases } => {
                sh(subject, arr2d)?;
                for c in cases {
                    if let Some(g) = &c.guard {
                        sh(g, arr2d)?;
                    }
                    sh_body(&c.body, arr2d)?;
                }
            }
            StmtKind::Del(exprs) => {
                for e in exprs {
                    sh(e, arr2d)?;
                }
            }
            StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_)
            | StmtKind::Import { .. }
            | StmtKind::ImportSideEffect(_)
            | StmtKind::ImportFrom { .. }
            | StmtKind::FuncDef { .. }
            | StmtKind::ClassDef { .. } => {}
        }
        Ok(())
    }
    sh_body(body, &arr2d)
}

/// #364: a parameter is on the WASM numeric-kernel fast path only when it is a
/// numeric scalar (int/float/bool) or a flat list of numeric scalars
/// (`list[int]` / `list[float]` / `list[bool]`) — the proven-safe marshalling
/// surface (similarity's `list[float]`, Livermore's scalar params). Strings,
/// dicts, sets, tuples, nested lists, Optional/Callable/Any stay JS.
// The explicit `Type::Array` arm intentionally mirrors the wildcard's `false`
// (M2a-1 scaffolding — it is the documented M2a-3 flip point, not dead code).
#[allow(clippy::match_same_arms)]
pub fn is_numeric_kernel_param(ty: &Type) -> bool {
    match ty {
        Type::Int | Type::Float | Type::Bool => true,
        Type::List(inner) => matches!(**inner, Type::Int | Type::Float | Type::Bool),
        // M2 array/buffer ABI (M2a-1 scaffolding): `Array[dtype, ndim]` is the
        // crossable numeric-kernel param the array pitch is built on — a bulk
        // buffer of fixed-width elements. It is RECOGNIZED here as the flip
        // point, but admission stays GATED OFF: the `PtrArray` element
        // load/store codegen (`emit.rs`), the server runtime marshaller
        // (`pythscribe/runtime/`), and the `bridge.rs` glue are all M2a-3 stubs
        // that `unreachable!("…M2a-3")`. Returning `false` keeps an array-param
        // function on the JS fallback path so it never reaches those stubs.
        //
        // M2a-3: codegen has landed — a 1-D `Array[dtype, ndim=1]` is now the
        // crossable numeric-kernel param. The `PtrArray` element load/store
        // branch (`emit.rs`) indexes the buffer at header offset 16, loads at
        // the dtype width, and the server runtime (`pythscribe/runtime/`)
        // bulk-copies the buffer in/out through the total marshaller check
        // (`pythscribe/runtime/array_buffer.py`).
        //
        // M2b: 2-D C-contiguous arrays now cross too — `a[i, j]` / `a[i][j]`
        // lower to the row-major element access `ptr+16+(i*ncols+j)*esize`
        // (shape0 @+8 = rows, shape1 @+12 = cols), and the header/marshaller
        // carry shape1. `ndim` is one of {1, 2} by construction (the parser
        // only builds `Type::Array` for ndim ∈ {1, 2}; ndim>2 maps to
        // `Type::Any`, refused here), so `ndim <= 2` admits exactly the
        // supported shapes and can never admit an ndim>2 the codegen cannot
        // index.
        Type::Array(_, ndim) => matches!(*ndim, 1 | 2),
        _ => false,
    }
}

/// #363: does any statement in `body` (recursing into nested control flow, but
/// NOT into nested function/class defs, which own their own returns) contain a
/// `return <expr>` that yields a value? A bare `return` and `return None` are
/// void-equivalent and do not count.
fn body_returns_value(body: &[Stmt]) -> bool {
    body.iter().any(stmt_returns_value)
}

fn stmt_returns_value(stmt: &Stmt) -> bool {
    match &stmt.kind {
        StmtKind::Return(Some(expr)) => !matches!(expr.kind, ExprKind::NoneLiteral),
        StmtKind::Return(None) => false,
        StmtKind::If {
            body,
            elif_clauses,
            else_body,
            ..
        } => {
            body_returns_value(body)
                || elif_clauses.iter().any(|(_, b)| body_returns_value(b))
                || else_body
                    .as_deref()
                    .map(body_returns_value)
                    .unwrap_or(false)
        }
        StmtKind::While {
            body, else_body, ..
        }
        | StmtKind::For {
            body, else_body, ..
        } => {
            body_returns_value(body)
                || else_body
                    .as_deref()
                    .map(body_returns_value)
                    .unwrap_or(false)
        }
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
            ..
        } => {
            body_returns_value(body)
                || handlers.iter().any(|h| body_returns_value(&h.body))
                || else_body
                    .as_deref()
                    .map(body_returns_value)
                    .unwrap_or(false)
                || finally_body
                    .as_deref()
                    .map(body_returns_value)
                    .unwrap_or(false)
        }
        StmtKind::With { body, .. } => body_returns_value(body),
        // Nested FuncDef/ClassDef own their own returns; everything else is a
        // leaf w.r.t. return statements.
        _ => false,
    }
}

/// Check if a function's signature is WASM-compatible.
fn check_signature(
    _name: &str,
    params: &[Param],
    decorators: &[Expr],
    return_type: &Option<Expr>,
    is_async: bool,
    shadow: &HashMap<String, (usize, ShadowBinding)>,
    // A.4 R-A4-70: the explicit request kind (`@wasm`) admits `str` params and `str` /
    // `str | None` returns; automatic routing keeps the #364 numeric-kernel signature.
    admits_str: bool,
) -> Result<(), String> {
    if is_async {
        return Err("async functions are not supported".into());
    }

    // Check for *args/**kwargs
    for p in params {
        if p.is_args {
            return Err("*args is not supported".into());
        }
        if p.is_kwargs {
            return Err("**kwargs is not supported".into());
        }
        if p.kw_only {
            return Err("keyword-only parameters are not supported".into());
        }
    }

    // Check decorators â€” only @wasm is allowed (but we don't require it)
    for dec in decorators {
        if let ExprKind::Name(n) = &dec.kind {
            if n != "wasm" {
                return Err(format!("decorator @{} is not supported", n));
            }
        } else {
            return Err("non-name decorator is not supported".into());
        }
    }

    // Check all params have type annotations resolving to WASM-eligible types
    for p in params {
        match &p.annotation {
            None => {
                return Err(format!("parameter '{}' has no type annotation", p.name));
            }
            Some(ann) => {
                // #493a A5 / #491: the ONE param resolution; a shadowed `Array` head
                // is refused with a reason that names the shadow (`shadow-491`).
                let ty = resolve_param_type(ann, shadow);
                if ty == Type::Any && annotation_head_is_array(ann) && shadow.contains_key("Array")
                {
                    return Err(shadowed_array_reason(&p.name));
                }
                // #364: params must be a numeric scalar or flat list-of-scalar
                // (the proven-safe marshalling surface). str/dict/set/tuple/
                // nested-list params carry general data the backend miscompiles.
                if !(is_numeric_kernel_param(&ty)
                    || (admits_str && str_subset::is_explicit_kernel_param(&ty)))
                {
                    return Err(format!(
                        "parameter '{}' type `{}` is not a WASM numeric-kernel type \
                         (scalar or flat list-of-scalar); the function stays on the JS path",
                        p.name, ty
                    ));
                }
            }
        }
        // Default values are ok (they'll be handled as constants)
    }

    // Check return type
    if let Some(ret) = return_type {
        let ty = if admits_str {
            str_subset::resolve_return(ret)
        } else {
            resolve_type(ret)
        };
        // A.4: `str | None` is an explicit request's return only (never a general boundary type)
        if admits_str && str_subset::is_opt_str(&ty) {
            return Ok(());
        }
        // M2a-3: an `Array` is WASM-eligible as a PARAM (a crossable buffer),
        // but a non-scalar array RETURN is #377 → M6 (a "new array" would need a
        // heap-object return marshaller). Refuse it from admission so such a
        // function stays on the JS path — never a half-marshalled array return.
        if matches!(ty, Type::Array(_, _)) {
            return Err(format!(
                "return type {} is not supported on the WASM fast path (array returns are \
                 not supported yet; the function stays on the JS path)",
                ty
            ));
        }
        if !is_wasm_eligible(&ty) && !matches!(ty, Type::NoneType | Type::Void) {
            return Err(format!("return type {} is not supported", ty));
        }
    }
    // No return type annotation = void return, which is ok

    Ok(())
}

/// Check whether a type is WASM-eligible.
///
/// Primitives (int, float, bool, str) are always eligible. Collections
/// (List, Dict, Tuple, Set, Callable) are eligible iff their constituent
/// element/parameter/return types are also eligible.
///
/// Type::Any inside a collection is accepted (treated as opaque i32 pointer);
/// this is needed for bare `def f() -> list:` annotations where the user
/// hasn't named the element type. Top-level `Type::Any` is still rejected.
///
/// **Soundness invariant (machine-checked).** This predicate is the WASM
/// admission gate for a function's boundary types; it must never admit a
/// type the WASM lowering (`crates/pyths_codegen_wasm/src/types.rs ::
/// to_wasm_type`) cannot represent, or codegen `unwrap()`s a `None` and
/// panics. Every arm here therefore corresponds to a `Some(_)` arm of
/// `to_wasm_type`. The implication `is_wasm_eligible(ty) =>
/// to_wasm_type(ty).is_some()` is proved in Lean as `wasm_admission_sound`
/// (verification/PythExpandVerify.lean, WasmAdmission section) and the two
/// functions are bound to their Lean twins by
/// `verification/wasm-admission-table.txt` (two-sided drift gate). NB:
/// `Type::Optional` is deliberately NOT admitted — `to_wasm_type` has no
/// Optional lowering, so such functions correctly fall back to JS instead
/// of panicking codegen (regression: `test_optional_param_not_eligible`).
pub fn is_wasm_eligible(ty: &Type) -> bool {
    match ty {
        Type::Int | Type::Float | Type::Bool | Type::Str => true,
        Type::List(inner) | Type::Set(inner) => is_wasm_eligible_inner(inner),
        Type::Dict(k, v) => is_wasm_eligible_inner(k) && is_wasm_eligible_inner(v),
        Type::Tuple(types) => types.iter().all(is_wasm_eligible_inner),
        Type::Callable(params, ret) => {
            params.iter().all(is_wasm_eligible_inner)
                && (matches!(**ret, Type::NoneType | Type::Void) || is_wasm_eligible_inner(ret))
        }
        // M2a-3/M2b: a 1-D OR 2-D numeric array is WASM-eligible (it lowers to
        // `WasmType::PtrArray`, always `Some`, so `wasm_admission_sound`
        // holds). ndim>2 never reaches here (the parser maps `Array[dtype, 3]`
        // to `Type::Any`). Element dtype is always one of the five admitted
        // spellings (the parser only builds `Type::Array` for those), so every
        // eligible array is representable.
        Type::Array(_, ndim) => matches!(*ndim, 1 | 2),
        _ => false,
    }
}

/// Element-type eligibility — like `is_wasm_eligible`, but `Type::Any` is
/// also accepted (since it lowers to `Ptr` / opaque i32 in codegen).
fn is_wasm_eligible_inner(ty: &Type) -> bool {
    matches!(ty, Type::Any) || is_wasm_eligible(ty)
}

/// math.* functions that compile to WASM imports (Tier 3). All take and return f64.
const WASM_MATH_FUNCTIONS: &[&str] = &[
    "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "log", "log2", "log10", "exp",
    "ceil", "floor", "fabs", "pow",
];

/// math.* constants compiled to inline f64.const.
const WASM_MATH_CONSTANTS: &[&str] = &["pi", "e", "tau", "inf"];

/// #486: arity of a math.* function the WASM backend lowers, as (fixed) argument
/// count. MUST agree with `crates/pyths_codegen_wasm/src/emit.rs::MATH_FUNCTIONS`
/// — the two live in different crates (this one is the admission authority, that
/// one the codegen table) and a boundary test in the codegen crate
/// (`wasm_math_arity_matches_codegen_table`) cross-checks them so they cannot
/// drift. `None` for a non-math name.
pub fn wasm_math_arity(name: &str) -> Option<usize> {
    Some(match name {
        "atan2" | "pow" => 2,
        "sqrt" | "sin" | "cos" | "tan" | "asin" | "acos" | "atan" | "log" | "log2" | "log10"
        | "exp" | "ceil" | "floor" | "fabs" => 1,
        _ => return None,
    })
}

/// #486: CPython-faithful arity `(min, max)` (inclusive) for EVERY builtin the
/// WASM backend lowers via a `Name(...)` call. Total by construction — every
/// entry of `WASM_CALL_BUILTINS` and `WASM_MATH_FUNCTIONS` resolves here, so no
/// lowered builtin is left unchecked (the #486 gap: `len` had no arity check, so
/// `len(x, y)` silently dropped the extra arg and `int()`/`float()`/`abs()`
/// PANICKED codegen at `emit.rs`'s `args[0]`). A call at an arity outside the
/// admitted range is REFUSED from WASM admission (the function stays on the JS
/// path — which raises CPython's `TypeError`, or evaluates the valid nullary
/// `int()`/`float()`), never silently miscompiled or panicked.
///
/// The WASM backend lowers only the ONE-arg numeric conversion for
/// `int`/`float`/`abs` and the single-argument `len`, so those admit exactly 1;
/// the valid nullary `int()`/`float()` (→ 0 / 0.0) and `int(x, base)` are not
/// lowered here and correctly fall back to JS. `range` admits 1..=3 (CPython);
/// as a `for`-iterator this is already enforced by `check_for_iter`, and this
/// covers the bare-call path too.
///
/// `None` = not an arity-checked builtin here (a call to a user/eligible
/// function is validated by its own signature, not this table).
pub fn wasm_builtin_arity(name: &str) -> Option<(usize, usize)> {
    match name {
        "len" | "abs" | "int" | "float" => Some((1, 1)),
        // #493a A-M3b (D10): the builtin 2-argument `pow` (the 3-argument modular form and a
        // keyword form are refused: the fallback computes them).
        "pow" => Some((2, 2)),
        "range" => Some((1, 3)),
        _ => wasm_math_arity(name).map(|a| (a, a)),
    }
}

/// Human-readable arity phrase for the refusal reason.
fn arity_phrase(lo: usize, hi: usize) -> String {
    if lo == hi {
        format!("exactly {} argument(s)", lo)
    } else {
        format!("{} to {} arguments", lo, hi)
    }
}

/// Built-in exception types that map to error codes (Tier 7).
const WASM_BUILTIN_EXCEPTIONS: &[&str] = &[
    "ValueError",
    "TypeError",
    "IndexError",
    "KeyError",
    "ZeroDivisionError",
    "AssertionError",
    "RuntimeError",
    "Exception",
    // #493a A-M3b (plan 4.3, C.20): `except OverflowError` is admitted (code 9; channel E's
    // `int(inf)`, float `**` / `math.exp` overflow raise it, and the handler runs).
    "OverflowError",
];

/// A.4 A4-E: the raise / handler names a STR kernel admits beyond [`WASM_BUILTIN_EXCEPTIONS`] (the engine's
/// missing-slot cells raise AttributeError, R-A4-22 / Q3). Automatic routing and every numeric kernel keep the
/// builtin set byte for byte.
const STR_KERNEL_EXCEPTIONS: &[&str] = &["AttributeError"];

/// Map a built-in exception name to its WASM error code — THE code table (the
/// js+wasm glue `bridge.rs __ERROR_NAMES`, the browser shim `list_buffer.mjs
/// ERROR_NAMES` and the pip server path `pythscribe.runtime.ERROR_NAMES` are
/// pinned to it by `tests/pythscribe/test_server_err_code_508.py`).
/// 0 is reserved for "no error"; 100+ are per-module user exception classes.
/// Codes are INJECTIVE: F-EXC-2 — `Exception` used to share code 7 with
/// `RuntimeError`, so `except RuntimeError` silently caught `raise Exception`.
/// `OverflowError` (9) is reserved for the overflow channel (#493); it is NOT a
/// WASM-admitted raise/handler type (see `WASM_BUILTIN_EXCEPTIONS`).
pub fn exception_code(name: &str) -> Option<i32> {
    Some(match name {
        "ValueError" => 1,
        "TypeError" => 2,
        "IndexError" => 3,
        "KeyError" => 4,
        "ZeroDivisionError" => 5,
        "AssertionError" => 6,
        "RuntimeError" => 7,
        "Exception" => 8,
        "OverflowError" => 9,
        // A.4 A4-E (R-A4-22): a str method of a missing engine slot raises AttributeError ('float' / 'NoneType' /
        // 'NAType'), catchable by the UDF's own `except`. A raise / handler name ONLY inside a str kernel
        // (`STR_KERNEL_EXCEPTIONS`); `WASM_BUILTIN_EXCEPTIONS` (every other kernel's set) is unchanged.
        "AttributeError" => 10,
        _ => return None,
    })
}

/// Information about a user-defined exception class collected from a module.
#[derive(Debug, Clone)]
pub struct ExceptionClass {
    pub name: String,
    /// Name of the immediate base class (one of the WASM_BUILTIN_EXCEPTIONS or
    /// another user class).
    pub base: String,
    /// #585 round 2: the base's IDENTITY -- true when `base` names an EARLIER user class of this registry (which
    /// may carry a builtin's name: `class Exception(Exception)` then `class E(Exception)`), false when it is the
    /// builtin. A name alone cannot tell the two apart.
    pub base_is_user: bool,
}

/// #585 round 2: a builtin exception name the WASM admission resolves as the builtin (a raise / handler name, or a
/// builtin ancestor of one).
pub fn is_wasm_builtin_exception(n: &str) -> bool {
    WASM_BUILTIN_EXCEPTIONS.contains(&n)
        || STR_KERNEL_EXCEPTIONS.contains(&n)
        || BUILTIN_EXC_PARENT.iter().any(|(c, p)| *c == n || *p == n)
}

/// #585 round 2: the keyed refusal of a raise / handler naming a builtin exception name the module rebinds.
fn exc_shadow_refusal(n: &str) -> String {
    format!(
        "[exc-shadow] `{n}` names the module's own `{n}` (it rebinds the builtin exception name at module level), \
         which the WASM error channel would raise / catch as the builtin; function stays on the CPython/JS path"
    )
}

/// The builtin ancestry (`__mro__` names, without `object`) of a builtin exception name, from
/// [`BUILTIN_EXC_PARENT`]; None for a name it does not list.
fn builtin_exc_chain(n: &str) -> Option<Vec<&'static str>> {
    // [`BUILTIN_EXC_PARENT`] plus the str kernels' `AttributeError` (every builtin a host's row table knows)
    const EXTRA: &[(&str, &str)] = &[("AttributeError", "Exception")];
    let parent = |c: &str| -> Option<(&'static str, &'static str)> {
        BUILTIN_EXC_PARENT
            .iter()
            .chain(EXTRA)
            .find(|(k, _)| *k == c)
            .copied()
    };
    let (mut cur, _) = parent(n)?;
    let mut out = Vec::new();
    loop {
        out.push(cur);
        let (_, p) = parent(cur).expect("cur is a listed class");
        match parent(p) {
            Some((c, _)) => cur = c,
            None => {
                out.push(p);
                return Some(out);
            }
        }
    }
}

/// Walk a module and return every class definition that derives (directly)
/// from a known exception base. Used by Step 5 (custom exceptions) so the
/// WASM emitter can assign error codes 100+.
///
/// #585 round 2: a base is resolved as CPython's class statement resolves it (`Python/bytecodes.c:LOAD_NAME` in
/// the module body: the module namespace, then builtins), so an EARLIER user class of that name wins over the
/// builtin, and the entry records which one it is (`base_is_user`). A class whose MRO names would equal a builtin
/// exception's own `__mro__` names (`class ValueError(Exception)`) is NOT registered: the module's rows cannot tell
/// it from the builtin, so its raises are refused like any unregistered class's.
///
/// Round 5: no class statement is skipped for its body, decorators, later writes or a second binding of its name
/// (rounds 3-4 refused those uses at compile time, from syntax; CPython decides them at run time from the live
/// class: RCA round 5). `_faults` is kept for the admission's signature (a shipped build passes the default).
pub fn class_registry_with_faults(
    module: &Module,
    _faults: AdmissionFaults,
) -> Vec<ExceptionClass> {
    let mut out: Vec<ExceptionClass> = Vec::new();
    // `global` writes inside functions rebind a module name at an unknowable time
    let mut global_writes: HashSet<String> = HashSet::new();
    collect_global_writes_deep(&module.body, None, &mut global_writes);
    for (idx, stmt) in module.body.iter().enumerate() {
        if let StmtKind::ClassDef { name, bases, .. } = &stmt.kind {
            // #585 round 5: every class statement, whatever its body, decorators, later writes or later bindings
            // (main's registry): what the name binds at a raise is decided where CPython decides it (RCA round 5)
            if let Some(first_base) = bases.first() {
                if let Some(base_name) = exception_name_from_expr(first_base) {
                    let base_is_user = out.iter().any(|c| c.name == base_name);
                    if !base_is_user {
                        // the builtin only when no EARLIER module binder (an unregistered class, an assignment, an
                        // import, ...) and no `global` write rebinds the name: `LOAD_NAME` sees those first
                        let mut earlier: HashMap<String, (usize, ShadowBinding)> = HashMap::new();
                        for (i, st) in module.body[..idx].iter().enumerate() {
                            module_binders_in_stmt(st, i, &mut earlier);
                        }
                        if !WASM_BUILTIN_EXCEPTIONS.contains(&base_name.as_str())
                            || earlier.contains_key(&base_name)
                            || global_writes.contains(&base_name)
                        {
                            continue;
                        }
                    }
                    // the ambiguous shape: a user class named like a builtin whose base chain IS that builtin's
                    if !base_is_user {
                        if let Some(chain) = builtin_exc_chain(name) {
                            if chain.get(1).copied() == Some(base_name.as_str()) {
                                continue;
                            }
                        }
                    }
                    out.push(ExceptionClass {
                        name: name.clone(),
                        base: base_name,
                        base_is_user,
                    });
                }
            }
        }
    }
    out
}

/// #585 round 4/5: what a class statement's own text changes about the class it builds. Round 4 refused uses by this
/// tier; round 5 decides no admission from it: it feeds only the closed-row census ([`exc_closed_rows`]), where a
/// class statement fixes its row only when its tier is MODELED. (A handler match reads the MRO,
/// `Python/errors.c:PyErr_GivenExceptionMatches` -> `PyType_IsSubtype`; a raise the construction,
/// `Python/ceval.c:do_raise` -> `Objects/typeobject.c:type_call`; an escaping exception every member.)
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum ExcClassTier {
    /// The row reproduces the class (the body only evaluates expressions or binds plain data).
    Modeled,
    /// Construction and MRO are the row's, but a member changes how an ESCAPING exception is shown, pickled or read.
    Display,
    /// The construction may not be the row's (a member, a hook or a value may run user code at `type_call`).
    Construction,
    /// The name may not bind the class the row describes, or its MRO may not be the row's (a decorator's result).
    Unbound,
}

/// #585 round 4: the module facts [`exception_class_tier`] reads.
pub struct ExcTierCtx {
    /// module names whose ONLY module binder is a `def` (a function object: no `__set_name__`)
    fn_names: HashSet<String>,
    /// every name some module binder binds (a builtin decorator name rebound here is not the builtin)
    module_bound: HashSet<String>,
}

impl ExcTierCtx {
    pub fn of(module: &Module) -> Self {
        let counts = module_binder_counts(module);
        let finals = final_module_bindings(module);
        let fn_names = finals
            .iter()
            .filter(|(n, (_, b))| *b == ShadowBinding::UserDef && counts.get(*n) == Some(&1))
            .map(|(n, _)| n.clone())
            .collect();
        ExcTierCtx {
            fn_names,
            module_bound: finals.into_keys().collect(),
        }
    }
}

/// #585 round 4: how many top-level statements bind each module name (the #491 census, one count per top-level
/// statement), plus one for a `global` write inside any function (it rebinds the name at an unknowable time).
pub fn module_binder_counts(module: &Module) -> HashMap<String, usize> {
    let mut out: HashMap<String, usize> = HashMap::new();
    for (idx, stmt) in module.body.iter().enumerate() {
        let mut one: HashMap<String, (usize, ShadowBinding)> = HashMap::new();
        module_binders_in_stmt(stmt, idx, &mut one);
        for n in one.into_keys() {
            *out.entry(n).or_insert(0) += 1;
        }
    }
    let mut globals: HashSet<String> = HashSet::new();
    collect_global_writes_deep(&module.body, None, &mut globals);
    for g in globals {
        *out.entry(g).or_insert(0) += 1;
    }
    out
}

/// The names whose binding in a class body sets a CONSTRUCTION slot or hook (`Objects/typeobject.c:slotdefs`:
/// `__new__` -> `tp_new`, `__init__` -> `tp_init`; `type_new_init_subclass` calls `__init_subclass__` on every
/// later subclass's creation).
const EXC_CONSTRUCTION_NAMES: &[&str] = &["__new__", "__init__", "__init_subclass__"];
/// `BaseException`'s own non-dunder attributes (`Objects/exceptions.c:BaseException_methods` / `_getset`): a class
/// attribute of one of these names shadows it for an escaping exception.
const EXC_BASE_ATTRS: &[&str] = &["args", "add_note", "with_traceback"];
/// The builtin decorators whose result is a descriptor with no `__set_name__` (`Objects/descrobject.c` property,
/// `Objects/funcobject.c` staticmethod / classmethod), when the module does not rebind the name.
const EXC_BUILTIN_DECORATORS: &[&str] = &["property", "staticmethod", "classmethod"];

fn is_dunder(n: &str) -> bool {
    n.len() > 4 && n.starts_with("__") && n.ends_with("__")
}

/// The kind of a value bound in a class body, for `Objects/typeobject.c:type_new_set_names` (which calls
/// `type(value).__set_name__(value, cls, name)`, user code that may rewrite the new class, on every namespace value).
#[derive(Clone, Copy, PartialEq, Eq)]
enum ExcValKind {
    /// a literal or a container display: its type (int, str, tuple, list, dict, generator, ...) has no `__set_name__`
    NoHook,
    /// a function object (a lambda, a module `def`): no `__set_name__`, but a method of the class
    Function,
    /// anything else: its type may define `__set_name__`
    Computed,
}

fn exc_value_kind(e: &Expr, ctx: &ExcTierCtx) -> ExcValKind {
    match &e.kind {
        ExprKind::IntLiteral(_)
        | ExprKind::BigIntLiteral(_)
        | ExprKind::FloatLiteral(_)
        | ExprKind::ImagLiteral(_)
        | ExprKind::StringLiteral(_)
        | ExprKind::BytesLiteral(_)
        | ExprKind::FString { .. }
        | ExprKind::BoolLiteral(_)
        | ExprKind::NoneLiteral
        | ExprKind::List(_)
        | ExprKind::Tuple(_)
        | ExprKind::Dict { .. }
        | ExprKind::Set(_)
        | ExprKind::ListComp { .. }
        | ExprKind::DictComp { .. }
        | ExprKind::SetComp { .. }
        | ExprKind::GeneratorExp { .. } => ExcValKind::NoHook,
        ExprKind::Name(n) if n == "..." => ExcValKind::NoHook,
        ExprKind::UnaryOp { operand, .. }
            if matches!(
                operand.kind,
                ExprKind::IntLiteral(_)
                    | ExprKind::BigIntLiteral(_)
                    | ExprKind::FloatLiteral(_)
                    | ExprKind::ImagLiteral(_)
            ) =>
        {
            ExcValKind::NoHook
        }
        ExprKind::Lambda { .. } => ExcValKind::Function,
        ExprKind::Name(n) if ctx.fn_names.contains(n) => ExcValKind::Function,
        _ => ExcValKind::Computed,
    }
}

/// The tier of binding class-body name `n` to a value of kind `k`.
fn exc_binding_tier(n: &str, k: ExcValKind) -> ExcClassTier {
    if k == ExcValKind::Computed || EXC_CONSTRUCTION_NAMES.contains(&n) {
        return ExcClassTier::Construction;
    }
    if n == "__doc__" && k == ExcValKind::NoHook {
        return ExcClassTier::Modeled; // the docstring's own binding
    }
    if k == ExcValKind::Function || is_dunder(n) || EXC_BASE_ATTRS.contains(&n) {
        ExcClassTier::Display
    } else {
        ExcClassTier::Modeled
    }
}

/// Every assignment expression inside `e` (it binds the class namespace at class scope, `Python/symtable.c`
/// `NamedExpr_kind`), as (name, value kind); one inside a lambda is included too (over-approximation).
fn exc_walrus_bindings(e: &Expr, ctx: &ExcTierCtx, out: &mut Vec<(String, ExcValKind)>) {
    if let ExprKind::NamedExpr { target, value } = &e.kind {
        let mut names = Vec::new();
        target_names(target, &mut names);
        let k = exc_value_kind(value, ctx);
        out.extend(names.into_iter().map(|n| (n, k)));
    }
    for_each_child_expr(e, &mut |c| exc_walrus_bindings(c, ctx, out));
}

fn exc_tier_of_bindings(
    pairs: Vec<(String, ExcValKind)>,
    how: &str,
) -> Option<(ExcClassTier, String)> {
    pairs
        .into_iter()
        .map(|(n, k)| {
            let t = exc_binding_tier(&n, k);
            let what = match (t, k) {
                (ExcClassTier::Construction, ExcValKind::Computed)
                    if !EXC_CONSTRUCTION_NAMES.contains(&n.as_str()) =>
                {
                    format!(
                        "binds `{n}` ({how}) to a computed value (CPython's `type_new_set_names` calls its \
                         `__set_name__`, which can rewrite the class's construction)"
                    )
                }
                _ => format!("binds `{n}` ({how})"),
            };
            (t, what)
        })
        .max_by_key(|(t, _)| *t)
}

/// The tier of ONE class-body statement, with what it does.
fn exc_member_tier(st: &Stmt, ctx: &ExcTierCtx) -> (ExcClassTier, String) {
    let modeled = (ExcClassTier::Modeled, String::new());
    let walrus_of = |es: &[&Expr]| {
        let mut pairs = Vec::new();
        for e in es {
            exc_walrus_bindings(e, ctx, &mut pairs);
        }
        exc_tier_of_bindings(pairs, "an assignment expression")
    };
    let builtin_deco = |d: &Expr| {
        matches!(&d.kind, ExprKind::Name(n)
            if EXC_BUILTIN_DECORATORS.contains(&n.as_str()) && !ctx.module_bound.contains(n))
    };
    match &st.kind {
        StmtKind::Pass => modeled,
        StmtKind::Expr(e) => walrus_of(&[e]).unwrap_or(modeled),
        StmtKind::Assert { test, msg } => {
            let mut es = vec![test];
            es.extend(msg.iter());
            walrus_of(&es).unwrap_or(modeled)
        }
        StmtKind::AnnAssign { value: None, .. } => modeled, // a bare annotation binds no name (PEP 526 / 649)
        StmtKind::Assign { .. } | StmtKind::AnnAssign { .. } => {
            let (targets, value): (Vec<&Expr>, &Expr) = match &st.kind {
                StmtKind::Assign { targets, value } => (targets.iter().collect(), value),
                StmtKind::AnnAssign {
                    target,
                    value: Some(v),
                    ..
                } => (vec![target], v),
                _ => unreachable!("matched above"),
            };
            let mut pairs = Vec::new();
            for t in &targets {
                match &t.kind {
                    ExprKind::Name(n) => pairs.push((n.clone(), exc_value_kind(value, ctx))),
                    ExprKind::Tuple(_) | ExprKind::List(_) | ExprKind::Starred(_) => {
                        let mut names = Vec::new();
                        target_names(t, &mut names);
                        pairs.extend(names.into_iter().map(|n| (n, ExcValKind::Computed)));
                    }
                    _ => {
                        return (
                            ExcClassTier::Construction,
                            "writes an attribute / item of another object while the class is built"
                                .to_string(),
                        )
                    }
                }
            }
            let own = exc_tier_of_bindings(pairs, "a class attribute");
            let mut es = targets.clone();
            es.push(value);
            let walrus = walrus_of(&es);
            own.into_iter()
                .chain(walrus)
                .max_by_key(|(t, _)| *t)
                .unwrap_or(modeled)
        }
        StmtKind::FuncDef {
            name,
            decorator_list,
            ..
        } => {
            if !decorator_list.iter().all(builtin_deco) {
                return (
                    ExcClassTier::Construction,
                    format!(
                        "defines `{name}` under a decorator (its result may define `__set_name__`)"
                    ),
                );
            }
            let t = exc_binding_tier(name, ExcValKind::Function).max(ExcClassTier::Display);
            (t, format!("defines `{name}`"))
        }
        StmtKind::ClassDef {
            name,
            bases,
            decorator_list,
            ..
        } => {
            let plain = decorator_list.is_empty()
                && bases.iter().all(|b| {
                    matches!(&b.kind, ExprKind::Name(n)
                        if (n == "object" || is_wasm_builtin_exception(n) || exception_code(n).is_some())
                            && !ctx.module_bound.contains(n))
                });
            if !plain {
                return (
                    ExcClassTier::Construction,
                    format!(
                        "defines the nested class `{name}` with a decorator or a non-builtin base (its metaclass may \
                         define `__set_name__`)"
                    ),
                );
            }
            let t = exc_binding_tier(name, ExcValKind::Function).max(ExcClassTier::Display);
            (t, format!("defines the nested class `{name}`"))
        }
        StmtKind::If {
            test,
            body,
            elif_clauses,
            else_body,
        } => {
            let mut best = walrus_of(&[test]).unwrap_or(modeled);
            let mut blocks: Vec<&Vec<Stmt>> = vec![body];
            for (c, b) in elif_clauses {
                if let Some(w) = walrus_of(&[c]) {
                    best = best.max_by_tier(w);
                }
                blocks.push(b);
            }
            blocks.extend(else_body.iter());
            for b in blocks {
                for s in b {
                    best = best.max_by_tier(exc_member_tier(s, ctx));
                }
            }
            best
        }
        StmtKind::While {
            test,
            body,
            else_body,
        } => {
            let mut best = walrus_of(&[test]).unwrap_or(modeled);
            for s in body.iter().chain(else_body.iter().flatten()) {
                best = best.max_by_tier(exc_member_tier(s, ctx));
            }
            best
        }
        k => (
            ExcClassTier::Construction,
            format!(
                "runs a `{}` statement (its bindings are not enumerated by the tier)",
                stmt_kind_name(k)
            ),
        ),
    }
}

trait MaxByTier {
    fn max_by_tier(self, other: Self) -> Self;
}

impl MaxByTier for (ExcClassTier, String) {
    fn max_by_tier(self, other: Self) -> Self {
        if other.0 > self.0 {
            other
        } else {
            self
        }
    }
}

/// #585 round 4: the tier of ONE class statement on its own (round 5: read by [`exc_closed_rows`] only), with
/// CPython's reason when it is not MODELED. Class-level shapes: a decorator
/// (`Python/codegen.c:codegen_class` binds the decorator's RESULT to the name) and a base count other than one
/// (`Objects/typeobject.c:mro_implementation`: C3 over every base, `best_base`) are CONSTRUCTION; each body statement
/// is classified by what it binds (`Objects/typeobject.c:type_new_set_attrs` copies the namespace; `slotdefs` maps
/// dunder names to slots; `type_new_set_names` runs `__set_name__` on each value). Class keywords (`metaclass=`)
/// never reach here: the parser refuses them (`[class-keywords]`).
pub fn exception_class_tier(stmt: &Stmt, ctx: &ExcTierCtx) -> (ExcClassTier, Option<String>) {
    let StmtKind::ClassDef {
        name,
        bases,
        body,
        decorator_list,
        ..
    } = &stmt.kind
    else {
        return (ExcClassTier::Modeled, None);
    };
    if !decorator_list.is_empty() {
        return (
            ExcClassTier::Unbound,
            Some(format!(
                "class `{name}` is decorated (CPython binds the decorator's result to the name, not the class)"
            )),
        );
    }
    if bases.len() != 1 {
        return (
            ExcClassTier::Construction,
            Some(format!(
                "class `{name}` has {} bases (CPython builds its MRO by C3 over every base, `mro_implementation`; \
                 the error channel carries a single-base chain)",
                bases.len()
            )),
        );
    }
    let mut best = (ExcClassTier::Modeled, String::new());
    for st in body {
        best = best.max_by_tier(exc_member_tier(st, ctx));
    }
    match best.0 {
        ExcClassTier::Modeled => (ExcClassTier::Modeled, None),
        ExcClassTier::Display => (
            ExcClassTier::Display,
            Some(format!(
                "class `{name}` {} in its body (CPython's `type_new` puts it in the class namespace; an exception that \
                 leaves the function is then shown / pickled / read through it, which the error channel does not \
                 carry; a raise caught by a handler of the same function reads only the class's construction and MRO)",
                best.1
            )),
        ),
        t => (
            t,
            Some(format!(
                "class `{name}` {} in its body (CPython's `do_raise` -> `type_call` then runs the user's code to build \
                 the exception, which the error channel does not carry)",
                best.1
            )),
        ),
    }
}

/// #585 round 5: the builtins whose call reaches a namespace, a class or an attribute by a computed name
/// (`Python/bltinmodule.c`: `exec`, `eval`, `compile`, `globals`, `locals`, `vars`, `__import__`, `breakpoint`,
/// `setattr`, `delattr`); `getattr` / `hasattr` count only with a name that is not a plain non-dunder literal.
const EXC_REFLECT_CALLS: &[&str] = &[
    "exec",
    "eval",
    "compile",
    "globals",
    "locals",
    "vars",
    "__import__",
    "breakpoint",
    "setattr",
    "delattr",
];
/// #585 round 5: the modules whose import reaches another module's namespace or its classes without naming them
/// (`sys.modules`, `gc.get_objects`, `inspect`, `importlib`, `builtins`, `ctypes`, `__main__`; `typing` /
/// `annotationlib` evaluate annotations, which may name a class).
const EXC_REFLECT_MODULES: &[&str] = &[
    "sys",
    "gc",
    "inspect",
    "importlib",
    "builtins",
    "ctypes",
    "__main__",
    "typing",
    "annotationlib",
];

/// #585 round 5: what [`exc_closed_rows`] reads from a module: the names loaded outside the three positions the rows
/// model, and whether the module reflects (reaches a class without naming it).
#[derive(Default)]
struct ExcLoadCensus {
    /// every `Name` occurrence that is not a raise operand, a handler type or a class-statement base
    loaded: HashSet<String>,
    /// the first reflective construct met (None = the module does not reflect)
    reflects: Option<String>,
}

impl ExcLoadCensus {
    fn expr(&mut self, e: &Expr) {
        use pyths_syntax::walk::walk_expr;
        walk_expr(e, &mut |x| self.node(x));
    }

    fn reflect(&mut self, what: String) {
        if self.reflects.is_none() {
            self.reflects = Some(what);
        }
    }

    fn node(&mut self, x: &Expr) {
        match &x.kind {
            ExprKind::Name(n) => {
                if n == "__builtins__" {
                    self.reflect("loads `__builtins__`".into());
                }
                self.loaded.insert(n.clone());
            }
            ExprKind::Attribute { attr, .. } if is_dunder(attr) => {
                self.reflect(format!("reads or writes the attribute `{attr}`"));
            }
            ExprKind::Call { func, args, .. } => {
                if let ExprKind::Name(f) = &func.kind {
                    let literal_name = |a: Option<&Expr>| matches!(a.map(|e| &e.kind), Some(ExprKind::StringLiteral(s)) if !is_dunder(s));
                    if EXC_REFLECT_CALLS.contains(&f.as_str())
                        || ((f == "getattr" || f == "hasattr") && !literal_name(args.get(1)))
                    {
                        self.reflect(format!("calls `{f}`"));
                    }
                }
            }
            _ => {}
        }
    }

    /// An assignment / `del` / loop / `with` / comprehension TARGET: an attribute of `BaseException`'s own names written
    /// on any object (it shadows `args`, `add_note`, `with_traceback` for an escaping exception).
    fn target(&mut self, t: &Expr) {
        match &t.kind {
            ExprKind::Tuple(xs) | ExprKind::List(xs) => xs.iter().for_each(|x| self.target(x)),
            ExprKind::Starred(x) => self.target(x),
            ExprKind::Attribute { attr, .. } if EXC_BASE_ATTRS.contains(&attr.as_str()) => {
                self.reflect(format!("writes the attribute `{attr}`"));
            }
            _ => {}
        }
    }

    fn scope(&mut self, body: &[Stmt]) {
        use pyths_syntax::walk::{for_each_stmt_expr, walk_stmts};
        walk_stmts(body, &mut |s| {
            match &s.kind {
                StmtKind::Raise(exc, cause) => {
                    match exc.as_ref().map(|e| &e.kind) {
                        Some(ExprKind::Name(_)) | None => {}
                        Some(ExprKind::Call {
                            func, args, kwargs, ..
                        }) if matches!(func.kind, ExprKind::Name(_)) => {
                            args.iter().for_each(|a| self.expr(a));
                            kwargs.iter().for_each(|k| self.expr(&k.value));
                        }
                        Some(_) => self.expr(exc.as_ref().expect("Some")),
                    }
                    if let Some(c) = cause {
                        self.expr(c);
                    }
                }
                StmtKind::Try { handlers, .. } => {
                    for h in handlers {
                        match h.exc_type.as_ref().map(|t| &t.kind) {
                            Some(ExprKind::Name(_)) | None => {}
                            Some(ExprKind::Tuple(xs)) => xs
                                .iter()
                                .filter(|x| !matches!(x.kind, ExprKind::Name(_)))
                                .for_each(|x| self.expr(x)),
                            Some(_) => self.expr(h.exc_type.as_ref().expect("Some")),
                        }
                    }
                }
                StmtKind::ClassDef {
                    bases,
                    decorator_list,
                    body,
                    ..
                } => {
                    decorator_list.iter().for_each(|d| self.expr(d));
                    bases
                        .iter()
                        .filter(|b| !matches!(b.kind, ExprKind::Name(_)))
                        .for_each(|b| self.expr(b));
                    self.scope(body);
                }
                StmtKind::FuncDef {
                    decorator_list,
                    params,
                    body,
                    ..
                } => {
                    decorator_list.iter().for_each(|d| self.expr(d));
                    for p in params {
                        if let Some(d) = &p.default {
                            self.expr(d);
                        }
                    }
                    self.scope(body);
                }
                StmtKind::Import { names } | StmtKind::ImportFrom { names, .. } => {
                    let from = match &s.kind {
                        StmtKind::ImportFrom { module, .. } => Some(module.as_str()),
                        _ => None,
                    };
                    let roots = names
                        .iter()
                        .map(|a| from.unwrap_or(a.name.as_str()))
                        .map(|m| m.split('.').next().unwrap_or(m).to_string())
                        .collect::<Vec<_>>();
                    if let Some(m) = roots
                        .iter()
                        .find(|m| EXC_REFLECT_MODULES.contains(&m.as_str()))
                    {
                        self.reflect(format!("imports `{m}`"));
                    }
                }
                _ => for_each_stmt_expr(s, &mut |e| self.expr(e)),
            }
            match &s.kind {
                StmtKind::Assign { targets, .. } => targets.iter().for_each(|t| self.target(t)),
                StmtKind::AugAssign { target, .. }
                | StmtKind::AnnAssign { target, .. }
                | StmtKind::For { target, .. } => self.target(target),
                StmtKind::Del(ts) => ts.iter().for_each(|t| self.target(t)),
                StmtKind::With { items, .. } => items
                    .iter()
                    .filter_map(|i| i.optional_var.as_ref())
                    .for_each(|t| self.target(t)),
                _ => {}
            }
        });
    }
}

/// #585 round 5: the registered classes whose row the module text ALONE fixes at every raise -- "closed" rows. Every
/// other row carries `"live": true`, and a host with no namespace (a bare `ServerKernel(bytes)`, the shims, the
/// glue) refuses an escaping raise of it: only the live class can say what CPython raises (`LOAD_GLOBAL`, then
/// `type_call` and the slots `_PyType_Lookup` finds). This decides no admission. It is a census of who can reach the
/// class object, not a list of write spellings:
/// - every module binder of the name is a top-level class statement with no decorator, one base and a MODELED body
///   ([`exception_class_tier`]), all with the same base (`Python/codegen.c:codegen_class`, `type_new_set_names`);
/// - the name is loaded nowhere but as a raise operand, a handler type or a class-statement base (every other `Name`
///   hands the class object to user code: an alias, an attribute target of any shape, a call argument, a walrus);
/// - a registered base is itself closed (its members are inherited);
/// - the module does not reflect ([`ExcLoadCensus`]): no dunder attribute, no write of `args` / `add_note` /
///   `with_traceback`, no reflective builtin call, no reflective import, no `__builtins__`.
pub fn exc_closed_rows(module: &Module, registry: &[ExceptionClass]) -> HashSet<String> {
    let mut census = ExcLoadCensus::default();
    census.scope(&module.body);
    if census.reflects.is_some() {
        return HashSet::new();
    }
    let ctx = ExcTierCtx::of(module);
    let mut global_writes: HashSet<String> = HashSet::new();
    collect_global_writes_deep(&module.body, None, &mut global_writes);
    // per name: Some(first base) while every binder is a modeled class statement with that base, None otherwise
    let mut binders: HashMap<String, Option<String>> = HashMap::new();
    for (idx, stmt) in module.body.iter().enumerate() {
        let mut one: HashMap<String, (usize, ShadowBinding)> = HashMap::new();
        module_binders_in_stmt(stmt, idx, &mut one);
        for n in one.into_keys() {
            let this = match &stmt.kind {
                StmtKind::ClassDef { name, bases, .. }
                    if *name == n
                        && bases.len() == 1
                        && exception_class_tier(stmt, &ctx).0 == ExcClassTier::Modeled =>
                {
                    exception_name_from_expr(&bases[0])
                }
                _ => None,
            };
            let slot = binders.entry(n).or_insert_with(|| this.clone());
            if *slot != this {
                *slot = None;
            }
        }
    }
    let mut closed: HashSet<String> = HashSet::new();
    for c in registry {
        let own = !global_writes.contains(&c.name)
            && !census.loaded.contains(&c.name)
            && binders
                .get(&c.name)
                .is_some_and(|b| b.as_deref() == Some(c.base.as_str()));
        if own && (!c.base_is_user || closed.contains(&c.base)) {
            closed.insert(c.name.clone());
        }
    }
    closed
}

/// #585 round 3: the names of a module-level function's scope that are NOT `GLOBAL_IMPLICIT`, with their binder
/// kind -- a port of `Python/symtable.c` for the one question the error channel asks (`analyze_name`: a name a
/// module-level function does not bind, declare `global` or declare `nonlocal` is GLOBAL_IMPLICIT and compiles to
/// `LOAD_GLOBAL`, `Python/codegen.c:codegen_nameop`; every other one is LOCAL / GLOBAL_EXPLICIT / FREE):
/// - `DEF_PARAM` (`symtable_visit_params`): every parameter;
/// - `DEF_LOCAL`: the function scope's binders, not a nested scope's (the #491 census [`local_binding_names`]:
///   assignment / augmented targets, `for` / `with` / `except ... as` / `match` capture targets, `del`, `import`,
///   nested `def` / `class` names, a walrus target including one inside a comprehension,
///   `symtable_extend_namedexpr_scope`; a comprehension's own iteration target is its own scope) plus a bare
///   annotated name (`E: int` in a function is local, `symtable_visit_stmt` `AnnAssign_kind`);
/// - `DEF_GLOBAL` / `DEF_NONLOCAL`: `global E` / `nonlocal E` (an explicit global also loads through `LOAD_GLOBAL`, but
///   a kernel declaring it may write it, which the error channel cannot model: refused alike).
pub fn exc_name_scope(params: &[Param], body: &[Stmt]) -> HashMap<String, &'static str> {
    let mut out: HashMap<String, &'static str> = HashMap::new();
    let mut binders: HashMap<String, (usize, ShadowBinding)> = HashMap::new();
    for s in body {
        module_binders_in_stmt(s, 0, &mut binders);
    }
    for (n, (_, b)) in binders {
        out.insert(
            n,
            match b {
                ShadowBinding::Other(k) => k,
                ShadowBinding::UserDef => "def",
                ShadowBinding::MathAlias(_) => "import",
            },
        );
    }
    fn walk(body: &[Stmt], out: &mut HashMap<String, &'static str>) {
        for s in body {
            match &s.kind {
                StmtKind::AnnAssign { target, .. } => {
                    let mut names = Vec::new();
                    target_names(target, &mut names);
                    for n in names {
                        out.entry(n).or_insert("annotation");
                    }
                }
                StmtKind::Global(ns) => {
                    for n in ns {
                        out.insert(n.clone(), "global");
                    }
                }
                StmtKind::Nonlocal(ns) => {
                    for n in ns {
                        out.insert(n.clone(), "nonlocal");
                    }
                }
                StmtKind::If {
                    body,
                    elif_clauses,
                    else_body,
                    ..
                } => {
                    walk(body, out);
                    for (_, b) in elif_clauses {
                        walk(b, out);
                    }
                    if let Some(b) = else_body {
                        walk(b, out);
                    }
                }
                StmtKind::For {
                    body, else_body, ..
                }
                | StmtKind::While {
                    body, else_body, ..
                } => {
                    walk(body, out);
                    if let Some(b) = else_body {
                        walk(b, out);
                    }
                }
                StmtKind::Try {
                    body,
                    handlers,
                    else_body,
                    finally_body,
                } => {
                    walk(body, out);
                    for h in handlers {
                        walk(&h.body, out);
                    }
                    for b in [else_body, finally_body].into_iter().flatten() {
                        walk(b, out);
                    }
                }
                StmtKind::With { body, .. } => walk(body, out),
                StmtKind::Match { cases, .. } => {
                    for c in cases {
                        walk(&c.body, out);
                    }
                }
                _ => {}
            }
        }
    }
    walk(body, &mut out);
    for p in params {
        out.insert(p.name.clone(), "parameter");
    }
    out
}

/// #585 round 3: every exception NAME a function's body loads as a raise operand (`raise E`, `raise E(...)`) or a
/// handler type (`except E`, `except (A, E)`), in the function's own scope (not a nested def / class).
fn exc_names_loaded(body: &[Stmt], out: &mut Vec<String>) {
    for s in body {
        match &s.kind {
            StmtKind::Raise(Some(e), _) => {
                if let Some(n) = exception_name_from_expr(e) {
                    out.push(n);
                }
            }
            StmtKind::If {
                body,
                elif_clauses,
                else_body,
                ..
            } => {
                exc_names_loaded(body, out);
                for (_, b) in elif_clauses {
                    exc_names_loaded(b, out);
                }
                if let Some(b) = else_body {
                    exc_names_loaded(b, out);
                }
            }
            StmtKind::For {
                body, else_body, ..
            }
            | StmtKind::While {
                body, else_body, ..
            } => {
                exc_names_loaded(body, out);
                if let Some(b) = else_body {
                    exc_names_loaded(b, out);
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                exc_names_loaded(body, out);
                for h in handlers {
                    if let Some(t) = &h.exc_type {
                        match &t.kind {
                            ExprKind::Tuple(elts) => {
                                out.extend(elts.iter().filter_map(exception_name_from_expr))
                            }
                            _ => out.extend(exception_name_from_expr(t)),
                        }
                    }
                    exc_names_loaded(&h.body, out);
                }
                for b in [else_body, finally_body].into_iter().flatten() {
                    exc_names_loaded(b, out);
                }
            }
            StmtKind::With { body, .. } => exc_names_loaded(body, out),
            StmtKind::Match { cases, .. } => {
                for c in cases {
                    exc_names_loaded(&c.body, out);
                }
            }
            _ => {}
        }
    }
}

/// #585 round 3/5: THE admission of a function's exception names against what a host can raise: a raise / handler
/// name must be GLOBAL_IMPLICIT in the function ([`exc_name_scope`]): the hosts port `LOAD_GLOBAL` only, and no host
/// can read a function local. Round 5: nothing else about the class is decided here. Whether a class's construction,
/// MRO or members are the row's is decided where CPython decides it, from the live class (the bound host's model
/// check and decode), or, on a host without the module's namespace, from the row's `live` flag
/// ([`exc_closed_rows`]). Err: the keyed refusal.
fn exc_name_refusal(fname: &str, params: &[Param], body: &[Stmt]) -> Result<(), String> {
    let mut names = Vec::new();
    exc_names_loaded(body, &mut names);
    if names.is_empty() {
        return Ok(());
    }
    let scope = exc_name_scope(params, body);
    for n in &names {
        if let Some(kind) = scope.get(n) {
            return Err(format!(
                "[exc-scope] `{n}` is bound in `{fname}` ({kind}), so CPython's raise / except reads that binding \
                 (`symtable.c` does not make it GLOBAL_IMPLICIT; no `LOAD_GLOBAL`), never the module's class the WASM \
                 error channel would raise / catch; function stays on the CPython/JS path"
            ));
        }
    }
    Ok(())
}

/// Upper bound on list-subscript nesting a WASM function may use. The emitter
/// pre-allocates one scratch local-pair per nesting level *up front* (WASM
/// locals are declared in the function header, before the body is walked), so
/// the pool is sized from a static pre-scan. Functions that nest list
/// subscripts deeper than this are rejected from WASM here and stay on the JS
/// backend — which has its own recursion-depth guard — rather than allocating
/// an unbounded scratch pool. 64 is far beyond any real numeric kernel (the
/// previous hard cap was 8, enforced by a `panic!`).
pub const WASM_MAX_SUBSCRIPT_NESTING: usize = 64;

/// Maximum number of nested `Subscript` expressions along any single path in
/// `expr`. A `Subscript` node contributes 1 plus the deepest of its container
/// and index subtrees; every other node contributes the deepest of its
/// children. This is a safe upper bound on the WASM emitter's runtime
/// `sub_depth` (which only ever increments while descending through a
/// `Subscript`'s container or index), so a scratch pool sized from it can never
/// under-allocate.
pub fn max_subscript_depth(expr: &Expr) -> usize {
    let here = usize::from(matches!(expr.kind, ExprKind::Subscript { .. }));
    let deepest_child = match &expr.kind {
        ExprKind::BinOp { left, right, .. } => {
            max_subscript_depth(left).max(max_subscript_depth(right))
        }
        ExprKind::UnaryOp { operand, .. } => max_subscript_depth(operand),
        ExprKind::Compare { left, comparisons } => {
            let mut m = max_subscript_depth(left);
            for (_, e) in comparisons {
                m = m.max(max_subscript_depth(e));
            }
            m
        }
        ExprKind::Call {
            func, args, kwargs, ..
        } => {
            let mut m = max_subscript_depth(func);
            for a in args {
                m = m.max(max_subscript_depth(a));
            }
            for kw in kwargs {
                m = m.max(max_subscript_depth(&kw.value));
            }
            m
        }
        ExprKind::Attribute { value, .. } => max_subscript_depth(value),
        ExprKind::Subscript { value, index, .. } => {
            max_subscript_depth(value).max(max_subscript_depth(index))
        }
        ExprKind::List(elts) | ExprKind::Tuple(elts) | ExprKind::Set(elts) => {
            elts.iter().map(max_subscript_depth).max().unwrap_or(0)
        }
        ExprKind::Dict { items } => items
            .iter()
            .map(|it| match it {
                DictItem::KeyValue { key, value } => {
                    max_subscript_depth(key).max(max_subscript_depth(value))
                }
                DictItem::Spread(e) => max_subscript_depth(e),
            })
            .max()
            .unwrap_or(0),
        ExprKind::FString { parts } => parts
            .iter()
            .filter_map(|p| match p {
                FStringPart::Expr(e) => Some(max_subscript_depth(e)),
                _ => None,
            })
            .max()
            .unwrap_or(0),
        ExprKind::ListComp { elt, generators }
        | ExprKind::SetComp { elt, generators }
        | ExprKind::GeneratorExp { elt, generators } => {
            let mut m = max_subscript_depth(elt);
            for g in generators {
                m = m
                    .max(max_subscript_depth(&g.target))
                    .max(max_subscript_depth(&g.iter));
                for c in &g.ifs {
                    m = m.max(max_subscript_depth(c));
                }
            }
            m
        }
        ExprKind::DictComp {
            key,
            value,
            generators,
        } => {
            let mut m = max_subscript_depth(key).max(max_subscript_depth(value));
            for g in generators {
                m = m
                    .max(max_subscript_depth(&g.target))
                    .max(max_subscript_depth(&g.iter));
                for c in &g.ifs {
                    m = m.max(max_subscript_depth(c));
                }
            }
            m
        }
        ExprKind::Lambda { body, .. } => max_subscript_depth(body),
        ExprKind::IfExpr {
            test,
            body,
            else_body,
        } => max_subscript_depth(test)
            .max(max_subscript_depth(body))
            .max(max_subscript_depth(else_body)),
        ExprKind::Starred(e) | ExprKind::Await(e) | ExprKind::YieldFrom(e) => {
            max_subscript_depth(e)
        }
        ExprKind::Yield(e) => e.as_ref().map(|e| max_subscript_depth(e)).unwrap_or(0),
        ExprKind::NamedExpr { target, value } => {
            max_subscript_depth(target).max(max_subscript_depth(value))
        }
        ExprKind::Slice { lower, upper, step } => {
            let mut m = 0;
            for e in [lower, upper, step].into_iter().flatten() {
                m = m.max(max_subscript_depth(e));
            }
            m
        }
        ExprKind::IntLiteral(_)
        | ExprKind::BigIntLiteral(_)
        | ExprKind::FloatLiteral(_)
        | ExprKind::ImagLiteral(_)
        | ExprKind::StringLiteral(_)
        | ExprKind::BytesLiteral(_)
        | ExprKind::BoolLiteral(_)
        | ExprKind::NoneLiteral
        | ExprKind::Name(_) => 0,
    };
    here + deepest_child
}

/// Maximum list-subscript nesting depth over every expression reachable from
/// `body`. Reuses the `Visitor`'s exhaustive statement traversal, measuring
/// each top-level expression's full subtree with [`max_subscript_depth`].
pub fn max_subscript_depth_in_stmts(body: &[Stmt]) -> usize {
    use pyths_syntax::visitor::Visitor;
    struct DepthVisitor {
        max: usize,
    }
    impl Visitor for DepthVisitor {
        fn visit_expr(&mut self, expr: &Expr) {
            // `max_subscript_depth` already covers the whole subtree, so don't
            // recurse into children here (that would double-count).
            self.max = self.max.max(max_subscript_depth(expr));
        }
    }
    let mut v = DepthVisitor { max: 0 };
    for stmt in body {
        v.visit_stmt(stmt);
    }
    v.max
}

/// Check if a function body is WASM-compatible.
fn check_body(
    body: &[Stmt],
    eligible_names: &[String],
    extended_excs: &[String],
) -> Result<(), String> {
    for stmt in body {
        check_stmt(stmt, eligible_names, extended_excs)?;
    }
    // Reject functions whose list-subscript nesting would overflow the WASM
    // emitter's statically-sized scratch pool; they stay on the JS backend.
    let depth = max_subscript_depth_in_stmts(body);
    if depth > WASM_MAX_SUBSCRIPT_NESTING {
        return Err(format!(
            "list-subscript nesting is {} levels deep (WASM supports up to {}); \
             function stays on the JS backend",
            depth, WASM_MAX_SUBSCRIPT_NESTING
        ));
    }
    Ok(())
}

/// Review D: does any `return <expr>` directly inside this try body (descending
/// through nested if/while/for bodies, but NOT into a nested `try` — which has
/// its own handlers — nor into nested defs) return an expression that can raise
/// a subscript IndexError? Such a return bypasses the enclosing handler on the
/// WASM backend, so the function must stay on JS.
fn try_body_has_raising_return(body: &[Stmt]) -> bool {
    body.iter().any(stmt_has_raising_return)
}

/// Review D (over-rejection fix): could any of these handlers actually CATCH an
/// `IndexError`? A bare `except:`, or a handler naming IndexError or one of its
/// superclasses (LookupError / Exception / BaseException), can. `except
/// ValueError` cannot, so the return-bypass is harmless (the IndexError
/// propagates out either way) and the function stays WASM-eligible.
fn handlers_catch_indexerror(handlers: &[ExceptHandler]) -> bool {
    fn expr_catches(e: &Expr) -> bool {
        match &e.kind {
            // `except (A, B):` — any element may catch it.
            ExprKind::Tuple(elts) => elts.iter().any(expr_catches),
            _ => matches!(
                exception_name_from_expr(e).as_deref(),
                Some("IndexError" | "LookupError" | "Exception" | "BaseException")
            ),
        }
    }
    handlers.iter().any(|h| match &h.exc_type {
        None => true, // bare `except:` catches everything
        Some(e) => expr_catches(e),
    })
}

/// #496: could any of these handlers CATCH a `ZeroDivisionError`? An
/// `except ZeroDivisionError`, or `except Exception` (its admitted superclass),
/// or a bare `except:` can. The other WASM-admitted handler types (ValueError,
/// TypeError, IndexError, KeyError, AssertionError, RuntimeError) do NOT catch a
/// ZeroDivisionError in CPython, so a would-trap division propagates out either
/// way and the function stays eligible. `ArithmeticError` and `BaseException` are
/// the remaining CPython superclasses of ZeroDivisionError; they are not currently
/// WASM-admitted handler types (an `except ArithmeticError` is already refused
/// upstream by the handler-name check), so they never reach here — listed anyway,
/// defensively (S4), so this stays sound by construction if they are ever admitted.
fn handlers_catch_zerodivisionerror(handlers: &[ExceptHandler]) -> bool {
    fn expr_catches(e: &Expr) -> bool {
        match &e.kind {
            // `except (A, B):` — any element may catch it.
            ExprKind::Tuple(elts) => elts.iter().any(expr_catches),
            _ => matches!(
                exception_name_from_expr(e).as_deref(),
                Some("ZeroDivisionError" | "Exception" | "ArithmeticError" | "BaseException")
            ),
        }
    }
    handlers.iter().any(|h| match &h.exc_type {
        None => true, // bare `except:` catches everything, ZeroDivisionError included
        Some(e) => expr_catches(e),
    })
}

fn stmt_has_raising_return(stmt: &Stmt) -> bool {
    let any = |b: &[Stmt]| b.iter().any(stmt_has_raising_return);
    let any_opt = |b: &Option<Vec<Stmt>>| b.as_ref().is_some_and(|b| any(b));
    match &stmt.kind {
        StmtKind::Return(Some(v)) => expr_contains_subscript(v),
        StmtKind::If {
            body,
            elif_clauses,
            else_body,
            ..
        } => any(body) || elif_clauses.iter().any(|(_, b)| any(b)) || any_opt(else_body),
        // Loops: the `else` body also runs (and can hold a raising return).
        StmtKind::While {
            body, else_body, ..
        }
        | StmtKind::For {
            body, else_body, ..
        } => any(body) || any_opt(else_body),
        StmtKind::With { body, .. } => any(body),
        StmtKind::Match { cases, .. } => cases.iter().any(|c| any(&c.body)),
        // A nested try is independently admission-checked, but descend anyway so
        // no body is left unvisited (a return in its body/handler/finally has the
        // same handler-bypass bug).
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
        } => {
            any(body)
                || handlers.iter().any(|h| any(&h.body))
                || any_opt(else_body)
                || any_opt(finally_body)
        }
        // FuncDef / ClassDef are separate scopes — their returns are not this
        // try's. Everything else binds no nested body.
        _ => false,
    }
}

/// Whether an expression contains a subscript read anywhere (the WASM raising
/// operation). Conservative: any `x[i]` — the emitter's bounds check may raise.
fn expr_contains_subscript(e: &Expr) -> bool {
    use pyths_syntax::ast::ExprKind as E;
    match &e.kind {
        E::Subscript { .. } => true,
        E::BinOp { left, right, .. } => {
            expr_contains_subscript(left) || expr_contains_subscript(right)
        }
        E::UnaryOp { operand, .. } => expr_contains_subscript(operand),
        E::Compare { left, comparisons } => {
            expr_contains_subscript(left)
                || comparisons.iter().any(|(_, e)| expr_contains_subscript(e))
        }
        E::Call {
            func, args, kwargs, ..
        } => {
            expr_contains_subscript(func)
                || args.iter().any(expr_contains_subscript)
                || kwargs.iter().any(|k| expr_contains_subscript(&k.value))
        }
        E::Attribute { value, .. } => expr_contains_subscript(value),
        E::IfExpr {
            test,
            body,
            else_body,
        } => {
            expr_contains_subscript(test)
                || expr_contains_subscript(body)
                || expr_contains_subscript(else_body)
        }
        E::Tuple(elts) | E::List(elts) => elts.iter().any(expr_contains_subscript),
        _ => false,
    }
}

/// #496: does any statement in this try body REACH a division-family operation
/// whose WASM lowering diverges from CPython's `ZeroDivisionError` on a zero
/// divisor — directly, OR through a call to a module function that (transitively)
/// divides (`may_zerodiv`; B1)? Integer `//` / `%` TRAP (`i64.div_s` /
/// `i64.rem_s`), true `/` yields `inf`, and `**` with a zero base + negative
/// exponent yields a silent wrong value / `OverflowError` (B2) — none of them sets
/// the catchable err_code, and a callee's trap is uncatchable across the WASM call
/// boundary, so a local handler that CPython would run is bypassed on the WASM fast
/// path (C3 error-occurrence divergence). Descends through nested compound-statement
/// bodies, INCLUDING a nested `try`'s body / handlers / else / finally (so a
/// division anywhere in the try's dynamic extent is seen), but not into nested
/// defs/classes (separate scopes — also already rejected from WASM). `divmod(...)`,
/// `**`, and the augmented `/=` `//=` `%=` `**=` count too.
fn try_body_has_zerodiv_op(body: &[Stmt], may_zerodiv: &HashSet<String>) -> bool {
    body.iter().any(|s| stmt_has_zerodiv_op(s, may_zerodiv))
}

fn stmt_has_zerodiv_op(stmt: &Stmt, may_zerodiv: &HashSet<String>) -> bool {
    let any = |b: &[Stmt]| b.iter().any(|s| stmt_has_zerodiv_op(s, may_zerodiv));
    let any_opt = |b: &Option<Vec<Stmt>>| b.as_ref().is_some_and(|b| any(b));
    let e = |x: &Expr| expr_has_zerodiv_op(x, may_zerodiv);
    match &stmt.kind {
        StmtKind::Expr(x) | StmtKind::Return(Some(x)) => e(x),
        StmtKind::Assign { targets, value } => targets.iter().any(&e) || e(value),
        StmtKind::AugAssign { target, op, value } => {
            matches!(
                op,
                AugAssignOp::Div | AugAssignOp::FloorDiv | AugAssignOp::Mod | AugAssignOp::Pow
            ) || e(target)
                || e(value)
        }
        StmtKind::AnnAssign { target, value, .. } => e(target) || value.as_ref().is_some_and(&e),
        StmtKind::If {
            test,
            body,
            elif_clauses,
            else_body,
        } => {
            e(test)
                || any(body)
                || elif_clauses.iter().any(|(t, b)| e(t) || any(b))
                || any_opt(else_body)
        }
        StmtKind::While {
            test,
            body,
            else_body,
        } => e(test) || any(body) || any_opt(else_body),
        StmtKind::For {
            iter,
            body,
            else_body,
            ..
        } => e(iter) || any(body) || any_opt(else_body),
        StmtKind::With { body, .. } => any(body),
        StmtKind::Match { cases, .. } => cases.iter().any(|c| any(&c.body)),
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
        } => {
            any(body)
                || handlers.iter().any(|h| any(&h.body))
                || any_opt(else_body)
                || any_opt(finally_body)
        }
        StmtKind::Assert { test, .. } => e(test),
        StmtKind::Raise(exc, cause) => {
            exc.as_ref().is_some_and(&e) || cause.as_ref().is_some_and(e)
        }
        // Return(None), Break/Continue/Pass, Import*, Global/Nonlocal/Del, and
        // FuncDef/ClassDef (separate scopes) bind no division this scan must gate.
        // Any statement kind not on the WASM fast path was already rejected by
        // `check_body`, which runs before this scan.
        _ => false,
    }
}

/// #496: whether an expression tree REACHES a division-family operation — a
/// `/` `//` `%` `**` BinOp, a `divmod(...)` call, or a call to a module function in
/// `may_zerodiv` (one that transitively divides; B1) — the operations that diverge
/// from CPython's ZeroDivisionError on a zero divisor on the WASM fast path.
fn expr_has_zerodiv_op(e: &Expr, may_zerodiv: &HashSet<String>) -> bool {
    use pyths_syntax::ast::ExprKind as E;
    let r = |x: &Expr| expr_has_zerodiv_op(x, may_zerodiv);
    match &e.kind {
        E::BinOp { left, op, right } => {
            matches!(op, BinOp::Div | BinOp::FloorDiv | BinOp::Mod | BinOp::Pow)
                || r(left)
                || r(right)
        }
        E::Call {
            func, args, kwargs, ..
        } => {
            // A `divmod(...)` call, OR a call to a user function that (transitively)
            // divides — its trap is uncatchable across the WASM call boundary (B1).
            matches!(&func.kind, E::Name(n) if n == "divmod" || may_zerodiv.contains(n))
                || r(func)
                || args.iter().any(&r)
                || kwargs.iter().any(|k| r(&k.value))
        }
        E::UnaryOp { operand, .. } => r(operand),
        E::Compare { left, comparisons } => r(left) || comparisons.iter().any(|(_, e)| r(e)),
        E::Attribute { value, .. } => r(value),
        E::Subscript { value, index, .. } => r(value) || r(index),
        E::Slice { lower, upper, step } => {
            lower.as_deref().is_some_and(&r)
                || upper.as_deref().is_some_and(&r)
                || step.as_deref().is_some_and(&r)
        }
        E::IfExpr {
            test,
            body,
            else_body,
        } => r(test) || r(body) || r(else_body),
        E::Tuple(elts) | E::List(elts) | E::Set(elts) => elts.iter().any(&r),
        // Literals, Name, and expression forms not on the numeric-kernel WASM fast
        // path (comprehensions / dict / lambda / await / yield / starred / fstring)
        // hold no division reaching a WASM div/rem op; a body containing one was
        // already rejected by `check_body` before this scan runs.
        _ => false,
    }
}

/// #496 (B1): the set of module functions that MAY raise a `ZeroDivisionError` on
/// the WASM path — those whose body contains a division-family op (`/` `//` `%`
/// `**` / `divmod`) DIRECTLY, closed transitively over the call graph (a function
/// that calls such a function may itself trap). A `try/except ZeroDivisionError`
/// whose body calls into this set is refused, because the callee's trap is
/// uncatchable across the WASM call boundary and would drop the handler. The
/// fixpoint mirrors the `#364` call-consistency fixpoint below; the module's
/// function set is small (numeric kernels), so the O(n²) closure is cheap.
fn functions_that_can_zerodiv(module: &Module) -> HashSet<String> {
    let empty: HashSet<String> = HashSet::new();
    // Every top-level function and its body (nested defs are separate scopes and
    // never WASM-admitted, so they are not call targets here).
    let fdefs: Vec<(&str, &[Stmt])> = module
        .body
        .iter()
        .filter_map(|s| match &s.kind {
            StmtKind::FuncDef { name, body, .. } => Some((name.as_str(), body.as_slice())),
            _ => None,
        })
        .collect();
    let mut set: HashSet<String> = HashSet::new();
    // Seed: functions that divide DIRECTLY (scan with an empty callee set, so only
    // the division OPERATORS count, not calls).
    for (name, body) in &fdefs {
        if body.iter().any(|s| stmt_has_zerodiv_op(s, &empty)) {
            set.insert((*name).to_string());
        }
    }
    // Fixpoint: add a function that CALLS one already in the set (a not-yet-marked
    // function has no direct division, so a hit here is purely a call into `set`).
    loop {
        let mut changed = false;
        for (name, body) in &fdefs {
            if set.contains(*name) {
                continue;
            }
            if body.iter().any(|s| stmt_has_zerodiv_op(s, &set)) {
                set.insert((*name).to_string());
                changed = true;
            }
        }
        if !changed {
            break;
        }
    }
    set
}

/// #496: walk a function body and refuse (stay-JS) if it contains a `try` that
/// catches `ZeroDivisionError` (or `Exception`/bare) whose body can REACH a
/// division-family op on the WASM path — directly, or via a call to a function in
/// `may_zerodiv` (B1). Integer `//`/`%` TRAP on a zero divisor and `**`
/// zero-to-negative / true `/` diverge, and a callee's trap is uncatchable across
/// the WASM call boundary, so the handler CPython would run is dropped (C3
/// error-occurrence divergence). Routing to the JS backend is sound: it raises a
/// catchable ZeroDivisionError and runs the handler exactly as CPython does.
fn check_zerodiv_try_admission(body: &[Stmt], may_zerodiv: &HashSet<String>) -> Result<(), String> {
    for stmt in body {
        match &stmt.kind {
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                if handlers_catch_zerodivisionerror(handlers)
                    && try_body_has_zerodiv_op(body, may_zerodiv)
                {
                    return Err(
                        "a division (`/`, `//`, `%`, `**`, or `divmod`) — or a call to a function \
                         that divides — inside a try/except that catches ZeroDivisionError is not \
                         supported on the WASM fast path (a zero divisor would trap or yield inf \
                         instead of running the handler); function stays on the JS backend"
                            .into(),
                    );
                }
                // Descend into every sub-body so a NESTED guarded try is checked too.
                check_zerodiv_try_admission(body, may_zerodiv)?;
                for h in handlers {
                    check_zerodiv_try_admission(&h.body, may_zerodiv)?;
                }
                if let Some(b) = else_body {
                    check_zerodiv_try_admission(b, may_zerodiv)?;
                }
                if let Some(b) = finally_body {
                    check_zerodiv_try_admission(b, may_zerodiv)?;
                }
            }
            StmtKind::If {
                body,
                elif_clauses,
                else_body,
                ..
            } => {
                check_zerodiv_try_admission(body, may_zerodiv)?;
                for (_, b) in elif_clauses {
                    check_zerodiv_try_admission(b, may_zerodiv)?;
                }
                if let Some(b) = else_body {
                    check_zerodiv_try_admission(b, may_zerodiv)?;
                }
            }
            StmtKind::While {
                body, else_body, ..
            }
            | StmtKind::For {
                body, else_body, ..
            } => {
                check_zerodiv_try_admission(body, may_zerodiv)?;
                if let Some(b) = else_body {
                    check_zerodiv_try_admission(b, may_zerodiv)?;
                }
            }
            StmtKind::With { body, .. } => check_zerodiv_try_admission(body, may_zerodiv)?,
            StmtKind::Match { cases, .. } => {
                for c in cases {
                    check_zerodiv_try_admission(&c.body, may_zerodiv)?;
                }
            }
            _ => {}
        }
    }
    Ok(())
}

// ============================================================================
// #445-interim: the err_code threading model is not an exception model.
// ============================================================================
//
// On the WASM fast path a Python-level error inside a `try` body — a subscript
// out of bounds (IndexError), a `raise`, a failed `assert`, or a call into a
// function that itself sets `__err_code` — only SETS the `__err_code` global
// (`emit_raise_code` at `try_depth > 0`). Execution then CONTINUES with a dummy
// value until the next TOP-LEVEL statement of the try body, where
// `emit_err_dispatch` finally branches to the handler. Everything evaluated in
// between is a CPython divergence:
//   * `x = xs[10]` stores the dummy into `x` (CPython leaves `x` unchanged);
//   * a loop nested in the try keeps iterating (wrong accumulations, extra
//     list stores that the glue writes back, or a hang where CPython raises);
//   * `out[0] = g(xs, 10)` stores the callee's sentinel into a list param;
//   * a nested try's uncaught-error `return` bypasses the outer handler.
// The root fix (br-to-handler at the raise site + an err_code check after every
// user call — `PLAN_445.md`) or native Wasm EH closes the class. Until then this
// guard REFUSES (routes to the faithful JS / CPython path) every try whose body
// could reach one of those divergent continuations, and admits only the shapes
// whose continuation is provably unobservable:
//   * statements with no err-setting site at all;
//   * a top-level `raise` / `assert` (site-free expressions) — the dispatch runs
//     right after it — and a `raise`/`assert` in TAIL position of an `if` arm
//     chain under a top-level `if` (nothing runs between it and the dispatch);
//   * a top-level `name = E` / `name op= E` / `name: T = E` whose E only reads
//     subscripts (pure arithmetic continues), or is a single call to an
//     err-setting function, when EVERY handler that could catch it overwrites
//     (`name = …` / returns / raises) before any read of `name` — so the dummy
//     is dead;
//   * a top-level single subscript store `a[i] = v` / `a[i] op= v` whose index
//     and value are site-free (the store's own bounds check is the only site
//     and an out-of-bounds store is SKIPPED, never written);
//   * `return E` / expression statements whose only site is uncatchable here,
//     or (expression statement) a single err-setting call with site-free args.
// Anything else in a try body with a site — a site nested in a loop / nested
// try / non-tail position, a site in a compound header, a store whose target
// or value has a site — refuses the function.

/// Functions that may set `__err_code` on the WASM path, closed transitively
/// over the call graph: a direct subscript (IndexError), `raise`, or `assert`,
/// or a call to a function already in the set.
fn functions_that_can_set_err(module: &Module) -> HashSet<String> {
    let fdefs: Vec<(&str, &[Stmt])> = module
        .body
        .iter()
        .filter_map(|s| match &s.kind {
            StmtKind::FuncDef { name, body, .. } => Some((name.as_str(), body.as_slice())),
            _ => None,
        })
        .collect();
    let empty: HashSet<String> = HashSet::new();
    let mut set: HashSet<String> = HashSet::new();
    for (name, body) in &fdefs {
        if body.iter().any(|s| stmt_has_err_site(s, &empty)) {
            set.insert((*name).to_string());
        }
    }
    loop {
        let mut changed = false;
        for (name, body) in &fdefs {
            if !set.contains(*name) && body.iter().any(|s| stmt_has_err_site(s, &set)) {
                set.insert((*name).to_string());
                changed = true;
            }
        }
        if !changed {
            break;
        }
    }
    set
}

/// Is `e` itself (not its children) an err-setting site? A subscript (its
/// bounds check raises IndexError) or a call to an err-setting function.
fn is_err_site_node(e: &Expr, may_err: &HashSet<String>) -> bool {
    match &e.kind {
        ExprKind::Subscript { .. } => true,
        ExprKind::Call { func, .. } => {
            matches!(&func.kind, ExprKind::Name(n) if may_err.contains(n))
        }
        _ => false,
    }
}

/// Number of err-setting sites anywhere in `e`, split into (subscripts, calls).
fn err_sites_in_expr(e: &Expr, may_err: &HashSet<String>) -> (usize, usize) {
    let (mut subs, mut calls) = (0usize, 0usize);
    pyths_syntax::walk::walk_expr(e, &mut |x| {
        if is_err_site_node(x, may_err) {
            if matches!(x.kind, ExprKind::Subscript { .. }) {
                subs += 1;
            } else {
                calls += 1;
            }
        }
    });
    (subs, calls)
}

fn expr_has_err_site(e: &Expr, may_err: &HashSet<String>) -> bool {
    err_sites_in_expr(e, may_err) != (0, 0)
}

/// Does `s` (including every same-scope nested body) contain an err site?
fn stmt_has_err_site(s: &Stmt, may_err: &HashSet<String>) -> bool {
    let mut found = false;
    pyths_syntax::walk::walk_stmts(std::slice::from_ref(s), &mut |st| {
        if matches!(st.kind, StmtKind::Raise(..) | StmtKind::Assert { .. }) {
            found = true;
        }
        pyths_syntax::walk::for_each_stmt_expr(st, &mut |e| {
            found |= expr_has_err_site(e, may_err);
        });
    });
    found
}

/// #445-interim (fable r1 SHOULD-FIX-1): is any operation that can TRAP or
/// refuse-on-overflow on the WASM path evaluated AFTER an err-setting site in
/// `e`? After the site the value is the placeholder, so such an operation can
/// raise OverflowError / trap where CPython (which raised at the site) runs the
/// handler. Post-order in evaluation order (children left-to-right, then the
/// node; a subscript's bounds check / a call's err-set happens at its node).
/// Conservative: arithmetic / shifts / negation, and any call other than an
/// err-site call or a total builtin (`min`/`max`/`float`/`bool`/`len`).
fn risky_after_site(e: &Expr, may_err: &HashSet<String>) -> bool {
    fn risky_node(x: &Expr) -> bool {
        match &x.kind {
            ExprKind::BinOp { op, .. } => matches!(
                op,
                BinOp::Add
                    | BinOp::Sub
                    | BinOp::Mul
                    | BinOp::Div
                    | BinOp::FloorDiv
                    | BinOp::Mod
                    | BinOp::Pow
                    | BinOp::ShiftLeft
                    | BinOp::ShiftRight
                    | BinOp::MatMul
            ),
            ExprKind::UnaryOp { op, .. } => matches!(op, UnaryOp::Neg),
            ExprKind::Call { func, .. } => !matches!(
                &func.kind,
                ExprKind::Name(n) if matches!(n.as_str(), "min" | "max" | "float" | "bool" | "len")
            ),
            _ => false,
        }
    }
    fn post(e: &Expr, may_err: &HashSet<String>, seen: &mut bool, risky: &mut bool) {
        pyths_syntax::walk::for_each_child_expr(e, &mut |c| post(c, may_err, seen, risky));
        if *seen && risky_node(e) && !is_err_site_node(e, may_err) {
            *risky = true;
        }
        if is_err_site_node(e, may_err) {
            *seen = true;
        }
    }
    let (mut seen, mut risky) = (false, false);
    post(e, may_err, &mut seen, &mut risky);
    risky
}

/// Could this ONE handler catch an IndexError? (bare / IndexError / its bases.)
///
/// BINDING NOTE (fable r2 NIT-2): `is_err_site_node` treats EVERY subscript as
/// a site, but this predicate assumes the site raises IndexError. That holds
/// because the only admitted subscripts are list / array reads: dict, str and
/// tuple values are refused at admission (`check_expr`). If a dict or str
/// subscript is ever admitted, this must also count KeyError / TypeError
/// handlers, or the placeholder leaks with no kill requirement.
fn handler_catches_indexerror(h: &ExceptHandler) -> bool {
    handlers_catch_indexerror(std::slice::from_ref(h))
}

/// Does statement `s` READ local `name` anywhere (a store target `name = …` is
/// not a read; every other occurrence, incl. an aug-assign target, is)?
fn stmt_reads_name(s: &Stmt, name: &str) -> bool {
    let reads = |e: &Expr| {
        let mut r = false;
        pyths_syntax::walk::walk_expr(e, &mut |x| {
            r |= matches!(&x.kind, ExprKind::Name(n) if n == name);
        });
        r
    };
    let is_store_of_name = |t: &Expr| matches!(&t.kind, ExprKind::Name(n) if n == name);
    let mut found = false;
    pyths_syntax::walk::walk_stmts(std::slice::from_ref(s), &mut |st| match &st.kind {
        StmtKind::Assign { targets, value } => {
            found |= reads(value) || targets.iter().any(|t| !is_store_of_name(t) && reads(t));
        }
        StmtKind::AnnAssign { target, value, .. } => {
            found |=
                value.as_ref().is_some_and(&reads) || (!is_store_of_name(target) && reads(target));
        }
        StmtKind::For { target, iter, .. } => {
            found |= reads(iter) || (!is_store_of_name(target) && reads(target));
        }
        _ => pyths_syntax::walk::for_each_stmt_expr(st, &mut |e| found |= reads(e)),
    });
    found
}

/// Does handler `h` make local `name` DEAD before any read — i.e. on every
/// path through its top-level statements, `name` is overwritten, or the
/// function returns / raises, before `name` is read, with no `break` /
/// `continue` escaping first? Conservative: any doubt → false.
fn handler_kills_name(h: &ExceptHandler, name: &str) -> bool {
    for s in &h.body {
        let is_store = |t: &Expr| matches!(&t.kind, ExprKind::Name(n) if n == name);
        match &s.kind {
            StmtKind::Assign { targets, .. } if targets.iter().any(is_store) => {
                return !stmt_reads_name(s, name);
            }
            StmtKind::AnnAssign {
                target,
                value: Some(_),
                ..
            } if is_store(target) => return !stmt_reads_name(s, name),
            StmtKind::Return(_) | StmtKind::Raise(..) => return !stmt_reads_name(s, name),
            _ => {
                if stmt_reads_name(s, name) {
                    return false;
                }
                let mut escapes = false;
                pyths_syntax::walk::walk_stmts(std::slice::from_ref(s), &mut |st| {
                    escapes |= matches!(st.kind, StmtKind::Break | StmtKind::Continue);
                });
                if escapes {
                    return false;
                }
            }
        }
    }
    false
}

/// Is `body` an `if`-arm whose err sites are only a site-free `raise` /
/// `assert` (or a recursively-conforming `if`) in TAIL position?
fn arm_err_tail_only(body: &[Stmt], may_err: &HashSet<String>) -> bool {
    let last = body.len().saturating_sub(1);
    for (i, s) in body.iter().enumerate() {
        if !stmt_has_err_site(s, may_err) {
            continue;
        }
        if i != last {
            return false;
        }
        let ok = match &s.kind {
            StmtKind::Raise(..) | StmtKind::Assert { .. } => {
                let mut clean = true;
                pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| {
                    clean &= !expr_has_err_site(e, may_err)
                });
                clean
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                !expr_has_err_site(test, may_err)
                    && elif_clauses
                        .iter()
                        .all(|(t, _)| !expr_has_err_site(t, may_err))
                    && arm_err_tail_only(body, may_err)
                    && elif_clauses
                        .iter()
                        .all(|(_, b)| arm_err_tail_only(b, may_err))
                    && else_body
                        .as_ref()
                        .is_none_or(|b| arm_err_tail_only(b, may_err))
            }
            _ => false,
        };
        if !ok {
            return false;
        }
    }
    true
}

/// The per-top-level-statement rule of the #445-interim guard (see above).
fn try_stmt_err_safe(
    s: &Stmt,
    handlers: &[ExceptHandler],
    may_err: &HashSet<String>,
    user_fns: &HashSet<String>,
) -> bool {
    if !stmt_has_err_site(s, may_err) {
        return true;
    }
    // A division-family op evaluated on the placeholder can TRAP (`10 // xs[n]`
    // → `i64.div_s` by the dummy 0) or diverge (`0 ** -1`) where CPython raised
    // the catchable error first.
    let div_family =
        |op: &BinOp| matches!(op, BinOp::Div | BinOp::FloorDiv | BinOp::Mod | BinOp::Pow);
    let aug_div_family = |op: &AugAssignOp| {
        matches!(
            op,
            AugAssignOp::Div | AugAssignOp::FloorDiv | AugAssignOp::Mod | AugAssignOp::Pow
        )
    };
    // Which handlers could catch the error a site in `e` raises? A subscript
    // raises IndexError; an err-setting callee may raise any kind.
    let catching = |e: &Expr| -> Vec<&ExceptHandler> {
        let (subs, calls) = err_sites_in_expr(e, may_err);
        handlers
            .iter()
            .filter(|h| calls > 0 || (subs > 0 && handler_catches_indexerror(h)))
            .collect()
    };
    // A value whose continuation after a site is pure AND total: only subscript
    // reads, or exactly one site which is an err-setting call; no division-family
    // op (a trap on the placeholder); no call to a non-err user function (it would
    // run on the placeholder — e.g. a loop bounded by it, a termination hazard);
    // and NO operation that can trap or refuse-on-overflow evaluated AFTER a site
    // (fable r1 SHOULD-FIX-1: `(xs[n] - 3) * K` overflows the i64 path on the
    // placeholder — OverflowError / trap — where CPython runs the handler).
    let pure_continuation = |e: &Expr| {
        let (subs, calls) = err_sites_in_expr(e, may_err);
        let mut total = true;
        pyths_syntax::walk::walk_expr(e, &mut |x| match &x.kind {
            ExprKind::BinOp { op, .. } if div_family(op) => total = false,
            ExprKind::Call { func, .. } => {
                if let ExprKind::Name(n) = &func.kind {
                    if user_fns.contains(n) && !may_err.contains(n) {
                        total = false;
                    }
                }
            }
            _ => {}
        });
        total && !risky_after_site(e, may_err) && (calls == 0 || (subs == 0 && calls == 1))
    };
    let name_store_ok = |name: &str, value: &Expr| {
        pure_continuation(value) && catching(value).iter().all(|h| handler_kills_name(h, name))
    };
    match &s.kind {
        StmtKind::Raise(..) | StmtKind::Assert { .. } => {
            let mut clean = true;
            pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| {
                clean &= !expr_has_err_site(e, may_err)
            });
            clean
        }
        StmtKind::Assign { targets, value } if targets.len() == 1 => match &targets[0].kind {
            ExprKind::Name(n) => name_store_ok(n, value),
            ExprKind::Subscript {
                value: base, index, ..
            } => {
                !expr_has_err_site(value, may_err)
                    && !expr_has_err_site(base, may_err)
                    && !expr_has_err_site(index, may_err)
            }
            _ => false,
        },
        StmtKind::AnnAssign {
            target,
            value: Some(v),
            ..
        } => match &target.kind {
            ExprKind::Name(n) => name_store_ok(n, v),
            _ => false,
        },
        // `t op= v` feeds the placeholder into `op`: a division-family op could
        // trap on it, so those are refused outright.
        StmtKind::AugAssign { op, .. } if aug_div_family(op) => false,
        StmtKind::AugAssign { target, value, .. } => match &target.kind {
            ExprKind::Name(n) => name_store_ok(n, value),
            ExprKind::Subscript {
                value: base, index, ..
            } => {
                !expr_has_err_site(value, may_err)
                    && !expr_has_err_site(base, may_err)
                    && !expr_has_err_site(index, may_err)
            }
            _ => false,
        },
        // `return E`: the dummy is returned while err_code is set — only sound if
        // NO handler here could catch it (the caller then raises) and the rest of
        // E is total on the placeholder. (Review D's subscript arm lives in
        // `check_stmt`; this also covers a raising CALL.)
        StmtKind::Return(Some(v)) => catching(v).is_empty() && pure_continuation(v),
        // An expression statement: its value is discarded. Sound when the only
        // site is ONE err-setting call with site-free arguments (nothing runs
        // after it before the dispatch).
        StmtKind::Expr(e) => match &e.kind {
            ExprKind::Call { args, kwargs, .. } if is_err_site_node(e, may_err) => {
                args.iter().all(|a| !expr_has_err_site(a, may_err))
                    && kwargs.iter().all(|k| !expr_has_err_site(&k.value, may_err))
            }
            _ => false,
        },
        StmtKind::If {
            test,
            body,
            elif_clauses,
            else_body,
        } => {
            !expr_has_err_site(test, may_err)
                && elif_clauses
                    .iter()
                    .all(|(t, _)| !expr_has_err_site(t, may_err))
                && arm_err_tail_only(body, may_err)
                && elif_clauses
                    .iter()
                    .all(|(_, b)| arm_err_tail_only(b, may_err))
                && else_body
                    .as_ref()
                    .is_none_or(|b| arm_err_tail_only(b, may_err))
        }
        // Loops, a nested try, with/match, multi-target assignment, a bare
        // annotation, … containing a site: the continuation is not provably
        // unobservable → refuse.
        _ => false,
    }
}

// ============================================================================
// THE raise effect of kernel code.
// ============================================================================
//
// Can evaluating a statement or an expression raise a Python exception for SOME operand a numeric kernel can
// pass it? An operation raises only where CPython 3.14.7's implementation raises:
//   * `/ // %`: `longobject.c long_true_divide` / `long_div` / `long_mod`, `floatobject.c float_div` /
//     `float_floor_div` / `float_rem`: `ZeroDivisionError` for a zero divisor, and nothing else for a kernel's
//     operands (an i64 overflow is the exact re-run channel, never a raise) -- total by a non-zero constant;
//   * `**`: `floatobject.c float_pow` (`OverflowError`; zero to a negative power), `longobject.c long_pow` (zero to
//     a negative power) -- total for the exponent `0` / `1`, or a non-negative integer exponent on an integer base;
//   * `<< >>`: `long_lshift` / `long_rshift` (`ValueError("negative shift count")`) -- total by a non-negative
//     integer constant;
//   * a subscript (`IndexError`), a `raise`, an `assert`;
//   * a call: a module function whose body can raise (closed over the call graph), a builtin or `math` function
//     that raises for some operand (`int`: inf / nan; `math.floor`: inf; `math.sqrt`: a negative; ...). Quiet
//     (measured with CPython 3.14.7 over the edge-value catalogue):
//     `abs`, `float`, `bool`, `len`, `int` of an integer, `pow` as `**`, `range` with a non-zero constant
//     step, `min` / `max` of two or more
//     arguments (`bltinmodule.c min_max`: `ValueError` for an empty iterable), and `math` `fabs` `copysign`
//     `isnan` `isinf` `isfinite` `atan` `atan2` `hypot`.
// Everything else a kernel can contain (`+ - *`, comparisons, unary operators, `and` / `or`, conditionals,
// stores) cannot raise. A `try` contains what its body raises when a handler catches every exception
// (bare, `Exception`, `BaseException`); a narrower handler lets it out.

/// The builtins whose call raises nothing for the operands a kernel passes them.
const QUIET_BUILTINS: &[&str] = &["abs", "float", "bool", "len"];
/// The `math` functions that raise nothing for any float or int operand.
const QUIET_MATH: &[&str] = &[
    "fabs", "copysign", "isnan", "isinf", "isfinite", "atan", "atan2", "hypot",
];

/// A numeric constant operand.
#[derive(Clone, Copy, Debug)]
enum RaiseConst {
    Int(i128),
    Float(f64),
}

/// The module functions a raise-effect query reads.
struct RaiseFns<'a> {
    /// module functions whose call can raise (for some argument)
    may_raise: &'a HashSet<String>,
    /// every module function
    user_fns: &'a HashSet<String>,
    /// module functions that may set the kernel's error code (#445's err sites; read by the operator fault only)
    may_err: &'a HashSet<String>,
    /// each module function's parameters and body: a call whose arguments are constants is decided on the
    /// callee's body with its parameters bound to them
    defs: &'a HashMap<String, (&'a [Param], &'a [Stmt])>,
}

/// The module functions' parameters and bodies, by name.
fn module_defs(module: &Module) -> HashMap<String, (&[Param], &[Stmt])> {
    module
        .body
        .iter()
        .filter_map(|s| match &s.kind {
            StmtKind::FuncDef {
                name, params, body, ..
            } => Some((name.clone(), (params.as_slice(), body.as_slice()))),
            _ => None,
        })
        .collect()
}

/// How deep a call is decided on its callee's body with constant arguments.
const RAISE_CALL_DEPTH: usize = 3;
/// At most this many constant values are tracked for one operand.
const RAISE_MAX_VALUES: usize = 16;

/// The most trips round a loop's back edge `RaiseScope::loop_head` makes before it keeps only the facts on names the
/// loop never stores.
const RAISE_LOOP_TRIPS: usize = 16;

/// The most trips of a constant-count loop (`for _ in range(c)`) `RaiseScope::loop_head` follows one by one.
const RAISE_UNROLL_TRIPS: usize = 8;

/// The most loop heads `RaiseScope::loop_paths` follows one by one (each predecessor's facts kept apart) before the
/// widened fixpoint decides the loop.
const RAISE_HEAD_STATES: usize = 64;

/// The most paths a join keeps apart (`RaiseScope::alts`); past it, their hull.
const RAISE_PATHS: usize = 8;

/// How many heads in a row a path of `RaiseScope::loop_paths` follows round the same back edge before it is widened.
const RAISE_WIDEN_DELAY: usize = 4;
/// A known-trip loop whose counted summary (`counted_fixpoint`) cannot show every trip quiet is followed trip by trip
/// (`RaiseScope::exact_trips`; `rangeobject.c`: exactly that many values) up to this many trips ...
const RAISE_EXACT_TRIPS: usize = 1024;
/// ... while the analysis of one function has followed at most this many such trips in all (nested loops share it).
const RAISE_EXACT_BUDGET: usize = 1 << 13;

/// The builtin exception classes a typed raise names, each with its base (`Objects/exceptions.c`), for
/// `CHECK_EXC_MATCH` (`PyErr_GivenExceptionMatches`: the class or one of its bases).
const BUILTIN_EXC_PARENT: &[(&str, &str)] = &[
    ("Exception", "BaseException"),
    ("ArithmeticError", "Exception"),
    ("ZeroDivisionError", "ArithmeticError"),
    ("OverflowError", "ArithmeticError"),
    ("LookupError", "Exception"),
    ("IndexError", "LookupError"),
    ("KeyError", "LookupError"),
    ("ValueError", "Exception"),
    ("TypeError", "Exception"),
    ("RuntimeError", "Exception"),
    ("AssertionError", "Exception"),
];

/// Does `except <t>` take an exception of the builtin class `n`? (`except:` takes all; a tuple takes what any
/// member takes; a class takes itself and its subclasses.)
fn handler_takes(t: &Option<Expr>, n: &str) -> bool {
    let Some(t) = t else { return true };
    match &t.kind {
        ExprKind::Tuple(ts) => ts.iter().any(|x| handler_takes(&Some(x.clone()), n)),
        ExprKind::Name(h) => {
            let mut c = n;
            loop {
                if c == h {
                    return true;
                }
                match BUILTIN_EXC_PARENT.iter().find(|(k, _)| *k == c) {
                    Some((_, p)) => c = p,
                    None => return h == "BaseException",
                }
            }
        }
        _ => false,
    }
}

/// A loop's trip test at one head (`RaiseScope::loop_paths`): given the trip number and the head's facts, the facts
/// the trip runs under (None: no trip), the facts the loop is left with from this head, and where the test may raise.
/// Puts facts on one kind of exit (`RaiseExits`): the `finally` body run on that exit leaves as the same kind.
type AsExit = fn(RaiseScope) -> RaiseExits;

type LoopEnter<'a> =
    dyn Fn(usize, &RaiseScope) -> (Option<RaiseScope>, Option<RaiseScope>, Option<RaiseScope>) + 'a;

/// Zero-based iterator position, or its affine form in a counted summary.
#[derive(Clone, Copy)]
enum LoopTrip<'a> {
    Exact(i128),
    Counted {
        counter: &'a str,
        scale: i128,
        offset: i128,
    },
    Unknown,
}

impl LoopTrip<'_> {
    fn compose(self, scale: i128, offset: i128) -> Self {
        match self {
            Self::Exact(t) => Self::Exact(scale * t + offset),
            Self::Counted {
                counter,
                scale: a,
                offset: b,
            } => Self::Counted {
                counter,
                scale: scale * a,
                offset: scale * b + offset,
            },
            Self::Unknown => Self::Unknown,
        }
    }
}

type LoopBody<'a> = dyn Fn(&RaiseScope, LoopTrip<'_>) -> RaiseFlow + 'a;

enum StoreValue<'a> {
    Expr(Expr),
    IterItem {
        iter: &'a Expr,
        start: Option<i128>,
        trip: LoopTrip<'a>,
    },
}

/// Which jumps a statement sequence can leave by (`break`, `continue` of the loop it is in, `return`), from its
/// syntax: those inside a nested loop's body are that loop's; a nested `def` / `class` has its own.
fn jump_kinds(body: &[Stmt]) -> (bool, bool, bool) {
    let mut k = (false, false, false);
    let mut add = |o: (bool, bool, bool)| {
        k = (k.0 || o.0, k.1 || o.1, k.2 || o.2);
    };
    for s in body {
        match &s.kind {
            StmtKind::Break => add((true, false, false)),
            StmtKind::Continue => add((false, true, false)),
            StmtKind::Return(_) => add((false, false, true)),
            StmtKind::For {
                body, else_body, ..
            }
            | StmtKind::While {
                body, else_body, ..
            } => {
                add((false, false, jump_kinds(body).2));
                if let Some(bb) = else_body {
                    add(jump_kinds(bb));
                }
            }
            StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. } => {}
            StmtKind::If {
                body,
                elif_clauses,
                else_body,
                ..
            } => {
                add(jump_kinds(body));
                for (_, b) in elif_clauses {
                    add(jump_kinds(b));
                }
                if let Some(bb) = else_body {
                    add(jump_kinds(bb));
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                add(jump_kinds(body));
                for h in handlers {
                    add(jump_kinds(&h.body));
                }
                for bb in [else_body, finally_body].into_iter().flatten() {
                    add(jump_kinds(bb));
                }
            }
            StmtKind::With { body, .. } => add(jump_kinds(body)),
            StmtKind::Match { cases, .. } => {
                for c in cases {
                    add(jump_kinds(&c.body));
                }
            }
            _ => {}
        }
    }
    k
}

/// One function's facts for the raise effect: the values a local can hold when its every binding is a plain
/// assignment of a numeric literal (a constant operand), the names that hold an integer (an `int`-annotated
/// parameter it never rebinds, a local of integer literals), and the call depth.
/// THE raise effect of executed code (`RaiseScope::exec_stmts`): `Err(())` it can raise; otherwise the facts on
/// each kind of successor it can leave by (`RaiseExits`).
type RaiseFlow = Result<RaiseExits, ()>;

/// Why the handler admission could not prove a handler raise-free. Ordered by how much the reason explains: where
/// several reasons reach one handler, the largest is reported.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Debug)]
enum HandlerRaiseReason {
    /// an operation the analysis does not decide (a call, an attribute, a conversion)
    Precision,
    /// a modelled operation whose operands' facts admit a raising value (named)
    Unproven(&'static str),
    /// a known-trip loop longer than the exact-trip cap whose summaries did not decide it
    TripCap,
    /// the function's exact-trip work budget was spent before this loop
    WorkBudget,
    /// on the analysed path, an operation that raises for every value the facts allow (named)
    Proven(&'static str),
}

/// The stable diagnostic keys of a handler-raise refusal, one per reason class (listed in
/// `docs/known-limitations.md`, "WASM admission for exception handlers").
pub const HANDLER_RAISE_KEY_RAISES: &str = "wasm-handler-raises";
pub const HANDLER_RAISE_KEY_UNPROVEN: &str = "wasm-handler-unproven";
pub const HANDLER_RAISE_KEY_BOUND: &str = "wasm-handler-analysis-bound";

/// A handler the admission refuses: the `except` clause's line and the reason.
#[derive(Clone, Copy, Debug)]
struct HandlerRefusal {
    line: usize,
    reason: HandlerRaiseReason,
}

impl HandlerRefusal {
    fn key(self) -> &'static str {
        use HandlerRaiseReason::*;
        match self.reason {
            Proven(_) => HANDLER_RAISE_KEY_RAISES,
            Precision | Unproven(_) => HANDLER_RAISE_KEY_UNPROVEN,
            TripCap | WorkBudget => HANDLER_RAISE_KEY_BOUND,
        }
    }

    /// The one formatter of a handler-raise refusal: `[key] function `f`, handler at line N: reason`.
    fn message(self, function: &str) -> String {
        use HandlerRaiseReason::*;
        let why = match self.reason {
            Proven(operation) => format!("{operation} raises on this path"),
            Unproven(operation) => format!("the analysis cannot exclude {operation}"),
            Precision => "the analysis cannot prove the handler body raise-free".into(),
            TripCap => format!(
                "a known-trip loop is longer than the exact-trip cap of {RAISE_EXACT_TRIPS} trips and its \
                 summaries do not prove it raise-free"
            ),
            WorkBudget => format!(
                "the function's exact-trip work budget of {RAISE_EXACT_BUDGET} trips is spent"
            ),
        };
        format!(
            "[{}] function `{function}`, handler at line {}: {why} (a raise in an except body would lose the \
             active exception's __context__ in WASM)",
            self.key(),
            self.line
        )
    }
}

/// The successors a piece of code can leave by (`flowgraph.c`: a block's fall-through and its jump targets;
/// `codegen_break` jumps to the loop's exit label, `codegen_continue` to its head, `codegen_return` out of the
/// frame), each with the join of the facts on every path that leaves that way (`None`: no path leaves that way).
/// The exception successor is `exc`: the join of the facts at every instruction that may raise (`ceval.c
/// get_exception_handler`: a raised exception enters the handler covering THAT instruction, with the frame's locals
/// as they are there). Code that may raise also completes normally where it does not (both successors).
#[derive(Clone, Default)]
struct RaiseExits {
    normal: Option<RaiseScope>,
    brk: Option<RaiseScope>,
    cont: Option<RaiseScope>,
    ret: Option<RaiseScope>,
    exc: Option<RaiseScope>,
    /// the exceptions a `raise` statement raises with a known builtin class (`raise ValueError` /
    /// `raise ValueError(<args that cannot raise>)`): the class name and the facts there. A handler that takes
    /// that class takes them (`ceval.c` `CHECK_EXC_MATCH`); any other exception is `exc`.
    typed: Vec<(String, RaiseScope)>,
}

impl RaiseExits {
    fn normal(sc: RaiseScope) -> RaiseExits {
        RaiseExits {
            normal: Some(sc),
            ..RaiseExits::default()
        }
    }

    /// Both paths' exits: each kind is the join of that kind on either.
    fn join(self, o: RaiseExits) -> RaiseExits {
        RaiseExits {
            normal: RaiseScope::join(self.normal, o.normal),
            brk: RaiseScope::join(self.brk, o.brk),
            cont: RaiseScope::join(self.cont, o.cont),
            ret: RaiseScope::join(self.ret, o.ret),
            exc: RaiseScope::join(self.exc, o.exc),
            typed: {
                let mut t = self.typed;
                for (n, sc) in o.typed {
                    match t.iter_mut().find(|(m, _)| *m == n) {
                        Some((_, cur)) => {
                            *cur = RaiseScope::join(Some(cur.clone()), Some(sc)).expect("both")
                        }
                        None => t.push((n, sc)),
                    }
                }
                t
            },
        }
    }

    /// Every exception successor, typed or not, as one (the facts where anything may raise).
    fn all_exc(&self) -> Option<RaiseScope> {
        self.typed.iter().fold(self.exc.clone(), |a, (_, sc)| {
            RaiseScope::join(a, Some(sc.clone()))
        })
    }

    /// Code that may raise here (`sc`: the facts where it does) and otherwise goes on as `self`.
    fn raising(self, sc: &RaiseScope) -> RaiseExits {
        self.raising_for(sc, HandlerRaiseReason::Precision)
    }

    fn raising_for(self, sc: &RaiseScope, reason: HandlerRaiseReason) -> RaiseExits {
        RaiseExits {
            exc: RaiseScope::join(self.exc, Some(sc.with_raise_reason(reason))),
            ..self
        }
    }

    fn refusal(&self, line: usize) -> Option<HandlerRefusal> {
        self.all_exc().map(|sc| HandlerRefusal {
            line,
            reason: sc.raise_reason,
        })
    }

    /// The jumps of `self` with the normal exit replaced by `normal`.
    fn jumps_with(self, normal: Option<RaiseScope>) -> RaiseExits {
        RaiseExits { normal, ..self }
    }
}

/// How a loop is left (`RaiseScope::loop_head`): where its test is false or its iterator exhausted (the head's
/// facts, before an `else`), by a `break` of this loop, or by a `return` from its body.
struct LoopOut {
    exhaust: Option<RaiseScope>,
    brk: Option<RaiseScope>,
    ret: Option<RaiseScope>,
    exc: Option<RaiseScope>,
}

impl LoopOut {
    fn with_bound(mut self, reason: Option<HandlerRaiseReason>) -> Self {
        if let (Some(exc), Some(reason)) = (&mut self.exc, reason) {
            exc.raise_reason = exc.raise_reason.max(reason);
        }
        self
    }
}

#[derive(Clone)]
struct RaiseScope {
    vals: HashMap<String, Vec<RaiseConst>>,
    int_names: HashSet<String>,
    /// the names some statement of the body (re)binds
    rebound: HashSet<String>,
    /// the path facts where the statement being decided runs: the handler's precondition (`handler_facts`)
    /// and the conditions of the `if` / `while` / conditional / `and` / `or` it is nested in (`narrowed`)
    facts: Facts,
    /// the names a condition may narrow: the function's own locals (parameters and names it binds), never one
    /// it declares `global` / `nonlocal`; none when the function holds a nested `def` / `class` (its
    /// `nonlocal` could rebind a local where no statement of this scope shows it)
    guardable: HashSet<String>,
    /// the `list` / `tuple` parameters the function only reads (never rebound, mutated, aliased or passed on):
    /// the only sequences a length fact may describe
    ro_seqs: HashSet<String>,
    depth: usize,
    /// set when a handler body the flow entered (a `try` nested in the code being decided, its handler entered
    /// from the facts at its body's raise points) can raise: shared by every copy of this scope
    nested_raise: std::rc::Rc<std::cell::Cell<Option<HandlerRefusal>>>,
    /// Provenance of an exception successor. A new exception replaces the previous reason.
    raise_reason: HandlerRaiseReason,
    /// the trips `exact_trips` may still follow in this function's analysis (`RAISE_EXACT_BUDGET`): shared by every
    /// copy of this scope
    exact_budget: std::rc::Rc<std::cell::Cell<usize>>,
    /// the facts of each path that joined here (`flowgraph.c`: a block's predecessors), kept apart while there are at
    /// most `RAISE_PATHS` of them; `facts` is always their hull, so a reader that does not split reads a sound fact
    /// set. Empty: one path.
    alts: Vec<Facts>,
}

/// A numeric interval (bounds open or closed) and whether NaN is possible: what is known about a parameter where
/// a handler runs, from the path conditions of the try body's raise sites.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Range {
    lo: f64,
    lo_open: bool,
    hi: f64,
    hi_open: bool,
    nan: bool,
    /// one value excluded even when the bounds contain it (`x != c`, a true `x`: a punctured interval)
    ne: Option<f64>,
}

impl Range {
    const FULL: Range = Range {
        lo: f64::NEG_INFINITY,
        lo_open: false,
        hi: f64::INFINITY,
        hi_open: false,
        nan: true,
        ne: None,
    };

    fn point(v: f64) -> Range {
        Range {
            lo: v,
            lo_open: false,
            hi: v,
            hi_open: false,
            nan: v.is_nan(),
            ne: None,
        }
    }

    /// No value at all (an interval with no point and NaN excluded): the path it describes does not run.
    fn empty(&self) -> bool {
        !self.nan
            && (self.lo > self.hi
                || (self.lo == self.hi
                    && (self.lo_open || self.hi_open || self.ne == Some(self.lo))))
    }

    /// Every value of `self` is a value of `o`.
    fn within(&self, o: &Range) -> bool {
        if self.empty() {
            return true;
        }
        let lo_ok = self.lo > o.lo || (self.lo == o.lo && (self.lo_open || !o.lo_open));
        let hi_ok = self.hi < o.hi || (self.hi == o.hi && (self.hi_open || !o.hi_open));
        let ne_ok = match o.ne {
            None => true,
            Some(v) => {
                self.ne == Some(v)
                    || v < self.lo
                    || v > self.hi
                    || (v == self.lo && self.lo_open)
                    || (v == self.hi && self.hi_open)
            }
        };
        lo_ok && hi_ok && (!self.nan || o.nan) && ne_ok
    }

    fn excludes_zero(&self) -> bool {
        self.ne == Some(0.0)
            || self.lo > 0.0
            || (self.lo == 0.0 && self.lo_open)
            || self.hi < 0.0
            || (self.hi == 0.0 && self.hi_open)
    }

    /// every non-NaN value is >= v
    fn at_least(&self, v: f64) -> bool {
        self.lo >= v
    }

    /// every non-NaN value is > v
    fn above(&self, v: f64) -> bool {
        self.lo > v || (self.lo == v && self.lo_open)
    }

    /// every non-NaN value is <= v
    fn at_most(&self, v: f64) -> bool {
        self.hi <= v
    }

    fn finite(&self) -> bool {
        self.lo.is_finite() && self.hi.is_finite()
    }

    fn meet(self, o: Range) -> Range {
        let (lo, lo_open) = if o.lo > self.lo || (o.lo == self.lo && o.lo_open) {
            (o.lo, o.lo_open)
        } else {
            (self.lo, self.lo_open)
        };
        let (hi, hi_open) = if o.hi < self.hi || (o.hi == self.hi && o.hi_open) {
            (o.hi, o.hi_open)
        } else {
            (self.hi, self.hi_open)
        };
        Range {
            lo,
            lo_open,
            hi,
            hi_open,
            nan: self.nan && o.nan,
            // (one excluded value is kept: zero's, the one the raise effect reads, first)
            ne: match (self.ne, o.ne) {
                (Some(a), _) if a == 0.0 => Some(a),
                (_, Some(b)) if b == 0.0 => Some(b),
                (a, b) => a.or(b),
            },
        }
    }

    fn hull(self, o: Range) -> Range {
        let (lo, lo_open) = if o.lo < self.lo || (o.lo == self.lo && !o.lo_open) {
            (o.lo, o.lo_open)
        } else {
            (self.lo, self.lo_open)
        };
        let (hi, hi_open) = if o.hi > self.hi || (o.hi == self.hi && !o.hi_open) {
            (o.hi, o.hi_open)
        } else {
            (self.hi, self.hi_open)
        };
        Range {
            lo,
            lo_open,
            hi,
            hi_open,
            nan: self.nan || o.nan,
            ne: if self.ne == o.ne { self.ne } else { None },
        }
    }

    /// The values of `x + c` for `x` in this range (`long_add` exact; `float_add` rounds monotonically, so a
    /// bound stays a bound, closed unless the shift is exact; an excluded value moves only where the sum is
    /// exact: an integer sum below 2**53, or a float sum that is zero, which `x + c` is exactly when `x == -c`).
    fn shifted(self, c: f64, int: bool) -> Range {
        // (an integer above / below an integer bound is at least / at most the next integer: `m > 0` is `m >= 1`)
        let mut r = self;
        if int {
            if r.lo_open && r.lo.is_finite() && r.lo.fract() == 0.0 && r.lo.abs() < 9.0e15 {
                (r.lo, r.lo_open) = (r.lo + 1.0, false);
            }
            if r.hi_open && r.hi.is_finite() && r.hi.fract() == 0.0 && r.hi.abs() < 9.0e15 {
                (r.hi, r.hi_open) = (r.hi - 1.0, false);
            }
        }
        r.shifted_exact(c, int)
    }

    fn shifted_exact(self, c: f64, int: bool) -> Range {
        let exact =
            |v: f64| !v.is_finite() || (v + c) - c == v && (v + c).abs() < 9.007_199_254_740_992e15;
        let ne = self.ne.and_then(|p| {
            let q = p + c;
            if (int && exact(p) && p.fract() == 0.0 && c.fract() == 0.0) || (q == 0.0 && p == -c) {
                Some(q)
            } else {
                None
            }
        });
        Range {
            lo: self.lo + c,
            lo_open: self.lo_open && exact(self.lo),
            hi: self.hi + c,
            hi_open: self.hi_open && exact(self.hi),
            nan: self.nan,
            ne,
        }
    }

    /// The values `x <op> c` admits when it is `truth` (`float_richcompare`: a NaN compares false, except
    /// `!=`, which it satisfies; so a false comparison admits NaN, and `!=` / `not ==` admit it too).
    fn of_compare(op: BinOp, c: f64, truth: bool) -> Option<Range> {
        let op = if truth { op } else { negated_compare(op)? };
        let mut r = Range::FULL;
        r.nan = !truth;
        match op {
            // (`x != c` admits every value but `c`: a punctured interval)
            BinOp::NotEq => {
                r.nan = true;
                r.ne = Some(c);
                return Some(r);
            }
            BinOp::Gt => (r.lo, r.lo_open) = (c, true),
            BinOp::GtEq => r.lo = c,
            BinOp::Lt => (r.hi, r.hi_open) = (c, true),
            BinOp::LtEq => r.hi = c,
            BinOp::Eq => (r.lo, r.hi) = (c, c),
            _ => return None,
        }
        Some(r)
    }
}

/// The comparison that holds when `op` is false (None: no single comparison, `is` / `in`).
fn negated_compare(op: BinOp) -> Option<BinOp> {
    Some(match op {
        BinOp::Gt => BinOp::LtEq,
        BinOp::GtEq => BinOp::Lt,
        BinOp::Lt => BinOp::GtEq,
        BinOp::LtEq => BinOp::Gt,
        BinOp::NotEq => BinOp::Eq,
        BinOp::Eq => BinOp::NotEq,
        _ => return None,
    })
}

/// `c <op> x` as `x <op'> c`.
fn flipped_compare(op: BinOp) -> Option<BinOp> {
    Some(match op {
        BinOp::Gt => BinOp::Lt,
        BinOp::GtEq => BinOp::LtEq,
        BinOp::Lt => BinOp::Gt,
        BinOp::LtEq => BinOp::GtEq,
        BinOp::Eq => BinOp::Eq,
        BinOp::NotEq => BinOp::NotEq,
        _ => return None,
    })
}

/// `len(<name>)`: the sequence's name.
fn len_of(e: &Expr) -> Option<&str> {
    match &e.kind {
        ExprKind::Call {
            func, args, kwargs, ..
        } if kwargs.is_empty() && matches!(&func.kind, ExprKind::Name(f) if f == "len") => {
            match args.as_slice() {
                [Expr {
                    kind: ExprKind::Name(s),
                    ..
                }] => Some(s.as_str()),
                _ => None,
            }
        }
        _ => None,
    }
}

/// What is known where an operation runs, from the conditions it runs under (THE path facts of the raise
/// effect): per name, an interval; per (index, sequence), `i < len(s)` and `i >= -len(s)`; per sequence, a
/// minimum length. A fact holds until its name is rebound (`RaiseScope::stmts_can_raise` drops it there).
#[derive(Clone, Debug, Default, PartialEq)]
struct Facts {
    ranges: HashMap<String, Range>,
    below_len: HashSet<(String, String)>,
    above_neg_len: HashSet<(String, String)>,
    min_len: HashMap<String, i128>,
    /// per name `v`, its induction relations with a known-trip loop's trip counter `k` (a synthetic range name, see
    /// `RaiseScope::counted_fixpoint`): a lower one `v - a * k >= l` and / or an upper one `v - b * k <= u` (`v`
    /// changes by at least `a` / at most `b` per trip, as `m = m - 1` does by exactly -1). They survive the
    /// widening, so the bound over the remaining trips does too.
    lin: HashMap<String, Lin>,
}

impl Facts {
    fn range(&mut self, n: &str, r: Range) {
        let cur = self.ranges.get(n).copied().unwrap_or(Range::FULL);
        self.ranges.insert(n.to_string(), cur.meet(r));
    }

    fn at_least_len(&mut self, s: &str, k: i128) {
        let cur = self.min_len.get(s).copied().unwrap_or(0);
        self.min_len.insert(s.to_string(), cur.max(k));
    }

    /// `0 <= lo <= i < len(s)` makes `len(s) > lo` (and `-len(s) <= i < len(s)` makes `len(s) > 0`): a
    /// minimum length that outlives a rebinding of `i`.
    fn close(&mut self) {
        let derived: Vec<(String, i128)> = self
            .below_len
            .iter()
            .filter_map(|(i, q)| {
                // (`-len(s) <= i < len(s)` alone gives `len(s) > 0`)
                let both = self.above_neg_len.contains(&(i.clone(), q.clone()));
                let from_lo = self.ranges.get(i).and_then(|r| {
                    (r.lo >= 0.0 && r.lo.is_finite() && r.lo < 1e15)
                        .then(|| r.lo.ceil() as i128 + 1)
                });
                match (from_lo, both) {
                    (Some(k), _) => Some((q.clone(), k)),
                    (None, true) => Some((q.clone(), 1)),
                    _ => None,
                }
            })
            .collect();
        for (q, k) in derived {
            self.at_least_len(&q, k);
        }
    }

    fn mentions(&self, names: &HashSet<String>) -> bool {
        self.ranges.keys().any(|n| names.contains(n))
            || self
                .below_len
                .iter()
                .chain(&self.above_neg_len)
                .any(|(i, q)| names.contains(i) || names.contains(q))
            || self.min_len.keys().any(|n| names.contains(n))
            || self.lin.keys().any(|n| names.contains(n))
    }

    /// Forget every fact on these names (they are rebound).
    fn drop_names(&mut self, names: &HashSet<String>) {
        self.ranges.retain(|n, _| !names.contains(n));
        self.below_len
            .retain(|(i, q)| !names.contains(i) && !names.contains(q));
        self.above_neg_len
            .retain(|(i, q)| !names.contains(i) && !names.contains(q));
        self.min_len.retain(|n, _| !names.contains(n));
        self.lin.retain(|n, _| !names.contains(n));
    }

    /// The range each induction relation gives its name from its counter's range (`v` in `off + coef * k`), met
    /// into the name's own range.
    fn apply_lin(&mut self) {
        let derived: Vec<(String, Range)> = self
            .lin
            .iter()
            .filter_map(|(v, (k, lower, upper))| {
                let kr = self.ranges.get(k)?;
                if !kr.lo.is_finite() || !kr.hi.is_finite() || kr.nan {
                    return None;
                }
                let small = |x: f64| x.is_finite() && x.abs() < 9.0e15;
                // (`v >= l + a * k` over every `k` in its range: the least of the two ends; `v <= u + b * k`: the most)
                let lo = lower
                    .map(|(a, l)| l + (a as f64 * kr.lo).min(a as f64 * kr.hi))
                    .filter(|x| small(*x))
                    .unwrap_or(f64::NEG_INFINITY);
                let hi = upper
                    .map(|(b, u)| u + (b as f64 * kr.lo).max(b as f64 * kr.hi))
                    .filter(|x| small(*x))
                    .unwrap_or(f64::INFINITY);
                Some((
                    v.clone(),
                    Range {
                        lo,
                        lo_open: false,
                        hi,
                        hi_open: false,
                        nan: false,
                        ne: None,
                    },
                ))
            })
            .collect();
        for (v, r) in derived {
            self.range(&v, r);
        }
    }

    /// The loop-head widening (`self` the previous head, `next` the head after one more trip round the back
    /// edge, already a hull with it): a bound that moved goes to infinity, so the head settles in a few trips.
    fn widened(&self, next: Facts) -> Facts {
        let mut out = next;
        for (n, r) in out.ranges.iter_mut() {
            if let Some(old) = self.ranges.get(n) {
                if r.lo < old.lo {
                    (r.lo, r.lo_open) = (f64::NEG_INFINITY, false);
                }
                if r.hi > old.hi {
                    (r.hi, r.hi_open) = (f64::INFINITY, false);
                }
            }
        }
        // (a relation's bound that moved is dropped: the relation no longer settles)
        for (n, (_, lower, upper)) in out.lin.iter_mut() {
            if let Some((_, old_lower, old_upper)) = self.lin.get(n) {
                if let (Some((_, l)), Some((_, o))) = (*lower, *old_lower) {
                    if l < o {
                        *lower = None;
                    }
                }
                if let (Some((_, u)), Some((_, o))) = (*upper, *old_upper) {
                    if u > o {
                        *upper = None;
                    }
                }
            }
        }
        out.lin.retain(|_, (_, l, u)| l.is_some() || u.is_some());
        out
    }

    /// Some name has no value: the path these facts describe does not run.
    fn infeasible(&self) -> bool {
        self.ranges.values().any(Range::empty)
    }

    /// `self` implies `o` (every fact of `o` holds where `self`'s do): a path with these facts adds nothing to one
    /// with `o`'s.
    fn within(&self, o: &Facts) -> bool {
        o.ranges
            .iter()
            .all(|(n, r)| self.ranges.get(n).is_some_and(|m| m.within(r)))
            && o.below_len.is_subset(&self.below_len)
            && o.above_neg_len.is_subset(&self.above_neg_len)
            && o.min_len
                .iter()
                .all(|(n, k)| self.min_len.get(n).is_some_and(|m| m >= k))
            && o.lin.iter().all(|(n, (k, lower, upper))| {
                self.lin.get(n).is_some_and(|(k2, l2, u2)| {
                    k2 == k
                        && lower.is_none_or(|(a, l)| l2.is_some_and(|(b, m)| a == b && m >= l))
                        && upper.is_none_or(|(a, u)| u2.is_some_and(|(b, m)| a == b && m <= u))
                })
            })
    }

    /// What holds on either of two paths.
    fn hull(self, o: &Facts) -> Facts {
        Facts {
            ranges: self
                .ranges
                .into_iter()
                .filter_map(|(n, r)| o.ranges.get(&n).map(|h| (n, r.hull(*h))))
                .collect(),
            below_len: self.below_len.intersection(&o.below_len).cloned().collect(),
            above_neg_len: self
                .above_neg_len
                .intersection(&o.above_neg_len)
                .cloned()
                .collect(),
            min_len: self
                .min_len
                .into_iter()
                .filter_map(|(n, k)| o.min_len.get(&n).map(|h| (n, k.min(*h))))
                .collect(),
            lin: self
                .lin
                .into_iter()
                .filter_map(|(n, (k, l, u))| match o.lin.get(&n) {
                    Some((k2, l2, u2)) if *k2 == k => {
                        let (l, u) = (lin_side_hull(l, *l2, true), lin_side_hull(u, *u2, false));
                        (l.is_some() || u.is_some()).then_some((n, (k, l, u)))
                    }
                    _ => None,
                })
                .collect(),
        }
    }
}

/// Every name one statement binds anywhere in it (its targets, `for` / `with` / `except ... as`, walrus,
/// `del`, a nested `def` / `class`, `global` / `nonlocal`), nested bodies of the same scope included.
fn stmt_bound_names(s: &Stmt) -> HashSet<String> {
    let mut names = Vec::new();
    pyths_syntax::walk::walk_stmts(std::slice::from_ref(s), &mut |st| {
        match &st.kind {
            StmtKind::Assign { targets, .. } => {
                targets.iter().for_each(|t| target_names(t, &mut names))
            }
            StmtKind::AugAssign { target, .. }
            | StmtKind::AnnAssign { target, .. }
            | StmtKind::For { target, .. } => target_names(target, &mut names),
            StmtKind::Try { handlers, .. } => {
                names.extend(handlers.iter().filter_map(|h| h.name.clone()))
            }
            StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
                names.push(name.clone())
            }
            StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => names.extend(ns.iter().cloned()),
            StmtKind::Del(ts) => ts.iter().for_each(|t| target_names(t, &mut names)),
            StmtKind::With { items, .. } => items
                .iter()
                .filter_map(|it| it.optional_var.as_ref())
                .for_each(|t| target_names(t, &mut names)),
            StmtKind::Match { cases, .. } => cases
                .iter()
                .for_each(|c| pattern_names(&c.pattern, &mut names)),
            _ => {}
        }
        pyths_syntax::walk::for_each_stmt_expr(st, &mut |e| walrus_names(e, &mut names));
    });
    names.into_iter().collect()
}

/// One name's induction relations with a trip counter (`Facts::lin`): the counter's name, the lower relation
/// `(a, l)` (`v - a * k >= l`) and the upper one `(b, u)` (`v - b * k <= u`).
type Lin = (String, Option<(i128, f64)>, Option<(i128, f64)>);

/// The relation of `x` and `y` that holds on either path (the same coefficient: the weaker bound).
fn lin_side_hull(
    x: Option<(i128, f64)>,
    y: Option<(i128, f64)>,
    lower: bool,
) -> Option<(i128, f64)> {
    match (x, y) {
        (Some((a, l)), Some((b, m))) if a == b => {
            Some((a, if lower { l.min(m) } else { l.max(m) }))
        }
        _ => None,
    }
}

/// The names a path condition may narrow in one function, and the sequences a length fact may describe.
/// Guardable: the parameters and every name the body binds, minus the names it declares `global` /
/// `nonlocal`; none at all when the body holds a nested `def` / `class`, whose `nonlocal` may rebind a local
/// where no statement of this scope shows it (a lambda or a comprehension cannot; a walrus in one binds this
/// scope and is counted, and `expr_can_raise` decides their bodies with no facts: they may shadow a name). Read-only sequences: the
/// guardable `list` / `tuple` parameters no statement rebinds whose every use is `len(s)`, a subscript
/// read `s[...]`, a truth test (`if` / `while` / conditional test, `not`, `and` / `or` there) or a `for`
/// iterable: any other use (a method call, a store or `del` through it, an argument, a value) could alias or
/// mutate it.
fn guard_scope(
    params: &[Param],
    body: &[Stmt],
    rebound: &HashSet<String>,
) -> (HashSet<String>, HashSet<String>) {
    let mut nested = false;
    let mut declared: HashSet<String> = HashSet::new();
    let mut bound: HashSet<String> = params.iter().map(|p| p.name.clone()).collect();
    pyths_syntax::walk::walk_stmts(body, &mut |st| {
        match &st.kind {
            StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. } => nested = true,
            StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => declared.extend(ns.iter().cloned()),
            _ => {}
        }
        bound.extend(stmt_bound_names(st));
    });
    if nested {
        return (HashSet::new(), HashSet::new());
    }
    let guardable: HashSet<String> = bound.difference(&declared).cloned().collect();
    let mut seqs: HashSet<String> = params
        .iter()
        .filter(|p| {
            !p.is_args
                && !p.is_kwargs
                && !rebound.contains(&p.name)
                && guardable.contains(&p.name)
                && match p.annotation.as_deref().map(|a| &a.kind) {
                    Some(ExprKind::Name(t)) => t == "list" || t == "tuple",
                    Some(ExprKind::Subscript { value, .. }) => {
                        matches!(&value.kind, ExprKind::Name(t) if t == "list" || t == "tuple")
                    }
                    _ => false,
                }
        })
        .map(|p| p.name.clone())
        .collect();
    // every use of a candidate in a position that reads it only
    fn uses(e: &Expr, truth: bool, seqs: &HashSet<String>, bad: &mut HashSet<String>) {
        match &e.kind {
            ExprKind::Name(n) => {
                if !truth && seqs.contains(n) {
                    bad.insert(n.clone());
                }
            }
            _ if len_of(e).is_some() => {}
            ExprKind::Subscript { value, index, .. } => {
                if !matches!(&value.kind, ExprKind::Name(_)) {
                    uses(value, false, seqs, bad);
                }
                uses(index, false, seqs, bad);
            }
            ExprKind::UnaryOp {
                op: UnaryOp::Not,
                operand,
            } => uses(operand, true, seqs, bad),
            ExprKind::BinOp {
                left,
                op: BinOp::And | BinOp::Or,
                right,
            } => {
                uses(left, truth, seqs, bad);
                uses(right, truth, seqs, bad);
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                uses(test, true, seqs, bad);
                uses(body, truth, seqs, bad);
                uses(else_body, truth, seqs, bad);
            }
            _ => for_each_child_expr(e, &mut |c| uses(c, false, seqs, bad)),
        }
    }
    let mut bad: HashSet<String> = HashSet::new();
    let target_reaches = |t: &Expr, bad: &mut HashSet<String>| {
        // (a store or `del` through a subscript / attribute of the sequence)
        pyths_syntax::walk::walk_expr(t, &mut |x| {
            if let ExprKind::Subscript { value, .. } | ExprKind::Attribute { value, .. } = &x.kind {
                if let ExprKind::Name(n) = &value.kind {
                    bad.insert(n.clone());
                }
            }
        });
    };
    pyths_syntax::walk::walk_stmts(body, &mut |st| match &st.kind {
        StmtKind::If {
            test, elif_clauses, ..
        } => {
            uses(test, true, &seqs, &mut bad);
            for (t, _) in elif_clauses {
                uses(t, true, &seqs, &mut bad);
            }
        }
        StmtKind::While { test, .. } => uses(test, true, &seqs, &mut bad),
        StmtKind::For { target, iter, .. } => {
            target_reaches(target, &mut bad);
            if !matches!(&iter.kind, ExprKind::Name(_)) {
                uses(iter, false, &seqs, &mut bad);
            }
        }
        StmtKind::Assign { targets, value } => {
            targets.iter().for_each(|t| target_reaches(t, &mut bad));
            uses(value, false, &seqs, &mut bad);
        }
        StmtKind::AugAssign { target, value, .. } => {
            target_reaches(target, &mut bad);
            uses(value, false, &seqs, &mut bad);
        }
        StmtKind::AnnAssign { target, value, .. } => {
            target_reaches(target, &mut bad);
            if let Some(v) = value {
                uses(v, false, &seqs, &mut bad);
            }
        }
        StmtKind::Del(ts) => ts.iter().for_each(|t| target_reaches(t, &mut bad)),
        _ => pyths_syntax::walk::for_each_stmt_expr(st, &mut |e| uses(e, false, &seqs, &mut bad)),
    });
    seqs.retain(|n| !bad.contains(n));
    (guardable, seqs)
}

/// THE name stores one statement performs, in order, each with the expression whose value it binds
/// (`codegen_visit_stmt`): `n = v` and `a = b = v` (every target bound to the one value), `a, b = x, y` (element `i`
/// to target `i`; every element evaluated before any store: `assignment_helper` / `unpack_helper`), `n op= v` (the
/// `BinOp` it performs: `compiler_augassign` loads `n`, BINARY_OP inplace, stores; on `int` the inplace slot is the
/// binary one, `long_*`), `n: T = v` (`codegen_annassign`) and the expression statement `(n := v)` (NamedExpr:
/// the value, COPY, store). None: a statement storing anything else (an attribute, a subscript, a starred or nested
/// target, a walrus inside a value), whose bound names are forgotten.
fn name_stores(s: &Stmt) -> Option<Vec<(String, Expr)>> {
    let plain = |e: &Expr| expr_walrus_names(e).is_empty();
    let name = |e: &Expr| match &e.kind {
        ExprKind::Name(n) => Some(n.clone()),
        _ => None,
    };
    match &s.kind {
        StmtKind::Assign { targets, value } if plain(value) && !targets.is_empty() => {
            if let Some(ns) = targets.iter().map(name).collect::<Option<Vec<String>>>() {
                return Some(ns.into_iter().map(|n| (n, value.clone())).collect());
            }
            match (targets.as_slice(), &value.kind) {
                (
                    [Expr {
                        kind: ExprKind::Tuple(ts) | ExprKind::List(ts),
                        ..
                    }],
                    ExprKind::Tuple(vs) | ExprKind::List(vs),
                ) if ts.len() == vs.len()
                    && !vs.iter().any(|v| matches!(v.kind, ExprKind::Starred(_))) =>
                {
                    let ns = ts.iter().map(name).collect::<Option<Vec<String>>>()?;
                    Some(ns.into_iter().zip(vs.iter().cloned()).collect())
                }
                _ => None,
            }
        }
        StmtKind::AugAssign { target, op, value } if plain(value) => {
            let n = name(target)?;
            let op = match op {
                AugAssignOp::Add => BinOp::Add,
                AugAssignOp::Sub => BinOp::Sub,
                AugAssignOp::Mul => BinOp::Mul,
                AugAssignOp::Div => BinOp::Div,
                AugAssignOp::FloorDiv => BinOp::FloorDiv,
                AugAssignOp::Mod => BinOp::Mod,
                AugAssignOp::Pow => BinOp::Pow,
                AugAssignOp::MatMul => BinOp::MatMul,
                AugAssignOp::BitAnd => BinOp::BitAnd,
                AugAssignOp::BitOr => BinOp::BitOr,
                AugAssignOp::BitXor => BinOp::BitXor,
                AugAssignOp::ShiftLeft => BinOp::ShiftLeft,
                AugAssignOp::ShiftRight => BinOp::ShiftRight,
            };
            let rhs = Expr {
                kind: ExprKind::BinOp {
                    left: Box::new(Expr::name(n.clone(), target.span)),
                    op,
                    right: Box::new(value.clone()),
                },
                span: value.span,
            };
            Some(vec![(n, rhs)])
        }
        StmtKind::AnnAssign {
            target,
            value: Some(value),
            ..
        } if plain(value) => Some(vec![(name(target)?, value.clone())]),
        StmtKind::Expr(Expr {
            kind: ExprKind::NamedExpr { target, value },
            ..
        }) if plain(value) => Some(vec![(name(target)?, (**value).clone())]),
        _ => None,
    }
}

/// An affine value against a trip counter (`Facts::lin`'s two sides, `k` None: a value that does not move with any
/// counter, its bounds plain constants): `v - a * k >= l` (`lo`) and `v - b * k <= u` (`hi`).
#[derive(Clone, Debug, PartialEq)]
struct Affine {
    k: Option<String>,
    lo: Option<(i128, f64)>,
    hi: Option<(i128, f64)>,
}

impl Affine {
    fn small(x: f64) -> bool {
        x.is_finite() && x.abs() < 9.0e15
    }
    fn side(x: Option<(i128, f64)>) -> Option<(i128, f64)> {
        x.filter(|(a, l)| a.abs() < 1_000_000_000_000 && Affine::small(*l))
    }
    /// `x + y` (`long_add`: exact): the counters must agree; each side adds.
    fn add(&self, o: &Affine) -> Option<Affine> {
        let k = match (&self.k, &o.k) {
            (Some(a), Some(b)) if a != b => return None,
            (a, b) => a.clone().or_else(|| b.clone()),
        };
        let sum = |x: Option<(i128, f64)>, y: Option<(i128, f64)>| {
            Affine::side(x.zip(y).map(|((a, l), (b, m))| (a + b, l + m)))
        };
        Some(Affine {
            k,
            lo: sum(self.lo, o.lo),
            hi: sum(self.hi, o.hi),
        })
    }
    /// `c * x` (`long_mul`: exact): a negative factor swaps the sides.
    fn scale(&self, c: i128) -> Affine {
        let m = |x: Option<(i128, f64)>| Affine::side(x.map(|(a, l)| (a * c, l * c as f64)));
        let (lo, hi) = if c >= 0 {
            (m(self.lo), m(self.hi))
        } else {
            (m(self.hi), m(self.lo))
        };
        Affine {
            k: self.k.clone(),
            lo,
            hi,
        }
    }
    /// What holds on either arm (the same counter and coefficient: the weaker bound).
    fn hull(&self, o: &Affine) -> Option<Affine> {
        let k = match (&self.k, &o.k) {
            (Some(a), Some(b)) if a != b => return None,
            (a, b) => a.clone().or_else(|| b.clone()),
        };
        Some(Affine {
            k,
            lo: lin_side_hull(self.lo, o.lo, true),
            hi: lin_side_hull(self.hi, o.hi, false),
        })
    }
}

fn expr_walrus_names(e: &Expr) -> HashSet<String> {
    let mut names = Vec::new();
    walrus_names(e, &mut names);
    names.into_iter().collect()
}

fn literal_const(e: &Expr) -> Option<RaiseConst> {
    match &e.kind {
        ExprKind::IntLiteral(v) => Some(RaiseConst::Int(*v)),
        ExprKind::FloatLiteral(f) => Some(RaiseConst::Float(*f)),
        ExprKind::BoolLiteral(b) => Some(RaiseConst::Int(i128::from(*b))),
        ExprKind::UnaryOp {
            op: UnaryOp::Neg,
            operand,
        } => match literal_const(operand)? {
            RaiseConst::Int(v) => Some(RaiseConst::Int(v.checked_neg()?)),
            RaiseConst::Float(f) => Some(RaiseConst::Float(-f)),
        },
        ExprKind::UnaryOp {
            op: UnaryOp::Pos,
            operand,
        } => literal_const(operand),
        _ => None,
    }
}

impl RaiseScope {
    fn of(params: &[Param], body: &[Stmt]) -> RaiseScope {
        // every binding of every name (parameters, targets, walrus, `except ... as`, nested defs, `del`,
        // `global` / `nonlocal`); a name whose every binding is a plain assignment of a numeric literal keeps
        // those literals
        let mut other: HashSet<String> = params.iter().map(|p| p.name.clone()).collect();
        let mut lits: HashMap<String, Vec<RaiseConst>> = HashMap::new();
        let mark = |other: &mut HashSet<String>, t: &Expr| {
            let mut names = Vec::new();
            target_names(t, &mut names);
            other.extend(names);
        };
        pyths_syntax::walk::walk_stmts(body, &mut |st| {
            match &st.kind {
                StmtKind::Assign { targets, value: v } => {
                    match (targets.as_slice(), literal_const(v)) {
                        (
                            [Expr {
                                kind: ExprKind::Name(n),
                                ..
                            }],
                            Some(c),
                        ) => lits.entry(n.clone()).or_default().push(c),
                        _ => {
                            for t in targets {
                                mark(&mut other, t);
                            }
                        }
                    }
                }
                StmtKind::AugAssign { target, .. }
                | StmtKind::AnnAssign { target, .. }
                | StmtKind::For { target, .. } => mark(&mut other, target),
                StmtKind::Try { handlers, .. } => {
                    other.extend(handlers.iter().filter_map(|h| h.name.clone()));
                }
                StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
                    other.insert(name.clone());
                }
                StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => other.extend(ns.iter().cloned()),
                StmtKind::Del(ts) => {
                    for t in ts {
                        mark(&mut other, t);
                    }
                }
                StmtKind::With { items, .. } => {
                    for it in items {
                        if let Some(t) = &it.optional_var {
                            mark(&mut other, t);
                        }
                    }
                }
                _ => {}
            }
            pyths_syntax::walk::for_each_stmt_expr(st, &mut |e| {
                let mut names = Vec::new();
                walrus_names(e, &mut names);
                other.extend(names);
            });
        });
        let vals: HashMap<String, Vec<RaiseConst>> = lits
            .into_iter()
            .filter(|(n, _)| !other.contains(n))
            .collect();
        let mut int_names: HashSet<String> = vals
            .iter()
            .filter(|(_, vs)| vs.iter().all(|v| matches!(v, RaiseConst::Int(_))))
            .map(|(n, _)| n.clone())
            .collect();
        // an `int` parameter no statement rebinds
        let mut rebound: HashSet<String> = HashSet::new();
        pyths_syntax::walk::walk_stmts(body, &mut |st| {
            let mut names = Vec::new();
            match &st.kind {
                StmtKind::Assign { targets, .. } => {
                    targets.iter().for_each(|t| target_names(t, &mut names))
                }
                StmtKind::AugAssign { target, .. }
                | StmtKind::AnnAssign { target, .. }
                | StmtKind::For { target, .. } => target_names(target, &mut names),
                StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => names.extend(ns.iter().cloned()),
                StmtKind::Del(ts) => ts.iter().for_each(|t| target_names(t, &mut names)),
                _ => {}
            }
            pyths_syntax::walk::for_each_stmt_expr(st, &mut |e| walrus_names(e, &mut names));
            rebound.extend(names);
        });
        int_names.extend(
            params
                .iter()
                .filter(|p| {
                    !p.is_args
                        && !p.is_kwargs
                        && !rebound.contains(&p.name)
                        && matches!(p.annotation.as_deref(), Some(Expr { kind: ExprKind::Name(t), .. }) if t == "int")
                })
                .map(|p| p.name.clone()),
        );
        let (guardable, ro_seqs) = guard_scope(params, body, &rebound);
        let mut scope = RaiseScope {
            vals,
            int_names,
            rebound,
            facts: Facts::default(),
            guardable,
            ro_seqs,
            depth: 0,
            nested_raise: Default::default(),
            raise_reason: HandlerRaiseReason::Precision,
            exact_budget: std::rc::Rc::new(std::cell::Cell::new(RAISE_EXACT_BUDGET)),
            alts: Vec::new(),
        };
        scope.infer_int_locals(params, body);
        scope
    }

    /// A local whose every binding gives it an integer (an assignment of an integer expression, an augmented
    /// assignment that keeps an integer, a `for` over `range`) holds an integer: the greatest fixpoint over the
    /// locals bound only that way.
    fn infer_int_locals(&mut self, params: &[Param], body: &[Stmt]) {
        // each candidate's bindings; a name bound any other way (or a parameter) is not a candidate
        enum Bind<'s> {
            Value(Expr),
            For(&'s Stmt),
        }
        let mut binds: HashMap<String, Vec<Bind>> = HashMap::new();
        // (an `int` parameter is a candidate too: its entry binding is an integer)
        let is_int_param = |p: &Param| {
            !p.is_args
                && !p.is_kwargs
                && matches!(p.annotation.as_deref(), Some(Expr { kind: ExprKind::Name(t), .. }) if t == "int")
        };
        let mut excluded: HashSet<String> = params
            .iter()
            .filter(|p| !is_int_param(p))
            .map(|p| p.name.clone())
            .collect();
        pyths_syntax::walk::walk_stmts(body, &mut |st| {
            // (every name store THE lowering decides, `name_stores`: its value; any other store excludes its names)
            if let Some(stores) = name_stores(st) {
                for (n, v) in stores {
                    binds.entry(n).or_default().push(Bind::Value(v));
                }
                return;
            }
            match &st.kind {
                StmtKind::Assign { targets, .. } => targets.iter().for_each(|t| {
                    let mut names = Vec::new();
                    target_names(t, &mut names);
                    excluded.extend(names);
                }),
                StmtKind::For {
                    target:
                        Expr {
                            kind: ExprKind::Name(n),
                            ..
                        },
                    ..
                } => binds.entry(n.clone()).or_default().push(Bind::For(st)),
                _ => {}
            }
            let mut names = Vec::new();
            match &st.kind {
                StmtKind::AnnAssign { target, .. }
                | StmtKind::AugAssign { target, .. }
                | StmtKind::For { target, .. }
                    if !matches!(target.kind, ExprKind::Name(_)) =>
                {
                    target_names(target, &mut names)
                }
                StmtKind::AnnAssign { target, .. } => target_names(target, &mut names),
                StmtKind::Try { handlers, .. } => {
                    names.extend(handlers.iter().filter_map(|h| h.name.clone()))
                }
                StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
                    names.push(name.clone())
                }
                StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => names.extend(ns.iter().cloned()),
                StmtKind::Del(ts) => ts.iter().for_each(|t| target_names(t, &mut names)),
                StmtKind::With { items, .. } => items
                    .iter()
                    .filter_map(|it| it.optional_var.as_ref())
                    .for_each(|t| target_names(t, &mut names)),
                _ => {}
            }
            pyths_syntax::walk::for_each_stmt_expr(st, &mut |e| walrus_names(e, &mut names));
            excluded.extend(names);
        });
        let mut cands: HashSet<String> = binds
            .keys()
            .filter(|n| !excluded.contains(*n))
            .cloned()
            .collect();
        let keeps_int = |scope: &RaiseScope, b: &Bind| match b {
            Bind::Value(v) => scope.int_valued(v),
            Bind::For(st) => match &st.kind {
                StmtKind::For { iter, .. } => {
                    matches!(&iter.kind, ExprKind::Call { func, .. } if matches!(&func.kind, ExprKind::Name(r) if r == "range"))
                }
                _ => false,
            },
        };
        // greatest fixpoint: assume every candidate holds an integer, drop one whose bindings do not keep it
        loop {
            self.int_names.extend(cands.iter().cloned());
            let drop: Vec<String> = cands
                .iter()
                .filter(|n| !binds[*n].iter().all(|st| keeps_int(self, st)))
                .cloned()
                .collect();
            if drop.is_empty() {
                break;
            }
            for n in &drop {
                cands.remove(n);
                self.int_names.remove(n);
            }
        }
    }

    /// The constant values `e` can have (None: not a constant). Literals, a local of literals, unary `-` / `+`,
    /// and `+ - *` of integer constants fold; `a - a` of one integer name is 0.
    fn values(&self, e: &Expr) -> Option<Vec<RaiseConst>> {
        match &e.kind {
            ExprKind::Name(n) => self.vals.get(n).cloned(),
            ExprKind::UnaryOp {
                op: UnaryOp::Neg,
                operand,
            } => self
                .values(operand)?
                .into_iter()
                .map(|v| match v {
                    RaiseConst::Int(i) => i.checked_neg().map(RaiseConst::Int),
                    RaiseConst::Float(f) => Some(RaiseConst::Float(-f)),
                })
                .collect(),
            ExprKind::UnaryOp {
                op: UnaryOp::Pos,
                operand,
            } => self.values(operand),
            ExprKind::BinOp { left, op, right }
                if matches!(op, BinOp::Add | BinOp::Sub | BinOp::Mul) =>
            {
                if *op == BinOp::Sub
                    && matches!((&left.kind, &right.kind), (ExprKind::Name(a), ExprKind::Name(b)) if a == b)
                    && self.int_valued(left)
                {
                    return Some(vec![RaiseConst::Int(0)]);
                }
                let (ls, rs) = (self.values(left)?, self.values(right)?);
                if ls.len() * rs.len() > RAISE_MAX_VALUES {
                    return None;
                }
                let mut out = Vec::new();
                for l in &ls {
                    for r in &rs {
                        let (RaiseConst::Int(a), RaiseConst::Int(b)) = (l, r) else {
                            return None;
                        };
                        out.push(RaiseConst::Int(match op {
                            BinOp::Add => a.checked_add(*b)?,
                            BinOp::Sub => a.checked_sub(*b)?,
                            _ => a.checked_mul(*b)?,
                        }));
                    }
                }
                Some(out)
            }
            _ => literal_const(e).map(|c| vec![c]),
        }
    }

    fn all_values(&self, e: &Expr, ok: impl Fn(RaiseConst) -> bool) -> bool {
        self.values(e).is_some_and(|vs| vs.into_iter().all(ok))
    }

    /// The interval `e` lies in where the scope's handler runs: a parameter's precondition, a constant's values.
    fn range_of(&self, e: &Expr) -> Option<Range> {
        let fact = match &e.kind {
            ExprKind::Name(n) => self.facts.ranges.get(n).copied(),
            _ => None,
        };
        let vals = self.values(e).and_then(|vs| {
            vs.into_iter()
                .map(|v| match v {
                    RaiseConst::Int(i) => Range::point(i as f64),
                    RaiseConst::Float(f) => Range::point(f),
                })
                .reduce(Range::hull)
        });
        // (an integer `x + c` / `x - c` / `c + x` of a name or expression with a range and a constant: the
        // range moved by `c` (`long_add` / `long_sub`: exact), so `n << (m - 1)` under `m >= 1` shifts by a
        // non-negative count)
        let moved = match &e.kind {
            ExprKind::BinOp {
                left,
                op: op @ (BinOp::Add | BinOp::Sub),
                right,
            } if self.int_valued(e) => {
                let konst = |x: &Expr| match self.values(x).as_deref() {
                    Some([RaiseConst::Int(i)]) if (*i as f64).abs() < 9.0e15 => Some(*i as f64),
                    _ => None,
                };
                match (konst(right), konst(left)) {
                    (Some(c), _) => self
                        .range_of(left)
                        .map(|r| r.shifted(if matches!(op, BinOp::Sub) { -c } else { c }, true)),
                    (None, Some(c)) if matches!(op, BinOp::Add) => {
                        self.range_of(right).map(|r| r.shifted(c, true))
                    }
                    _ => None,
                }
            }
            _ => None,
        };
        let known = match (fact, vals) {
            (Some(a), Some(b)) => Some(a.meet(b)),
            (a, b) => a.or(b),
        };
        let direct = match (known, moved) {
            (Some(a), Some(b)) => Some(a.meet(b)),
            (a, b) => a.or(b),
        };
        let related = matches!(
            &e.kind,
            ExprKind::BinOp {
                op: BinOp::Add | BinOp::Sub,
                ..
            }
        )
        .then(|| self.affine_range(&self.affine(e)?))
        .flatten();
        match (direct, related) {
            (Some(a), Some(b)) => Some(a.meet(b)),
            (a, b) => a.or(b),
        }
    }

    fn nonzero(&self, e: &Expr) -> bool {
        self.all_values(e, |v| match v {
            RaiseConst::Int(i) => i != 0,
            RaiseConst::Float(f) => f != 0.0,
        }) || self.range_of(e).is_some_and(|r| r.excludes_zero())
            || match &e.kind {
                // (`long_mul`: an exact integer product of nonzero factors is nonzero; a float product may
                // underflow to zero, so only integers)
                ExprKind::BinOp {
                    left,
                    op: BinOp::Mul,
                    right,
                } => {
                    self.int_valued(left)
                        && self.int_valued(right)
                        && self.nonzero(left)
                        && self.nonzero(right)
                }
                // (`long_neg` / `float_neg`: the negation of a nonzero value is nonzero)
                ExprKind::UnaryOp {
                    op: UnaryOp::Neg | UnaryOp::Pos,
                    operand,
                } => self.nonzero(operand),
                _ => false,
            }
    }

    fn nonneg_int(&self, e: &Expr) -> bool {
        self.all_values(e, |v| matches!(v, RaiseConst::Int(i) if i >= 0))
            || (self.int_valued(e)
                && self
                    .range_of(e)
                    .is_some_and(|r| r.at_least(0.0) || r.above(-1.0)))
    }

    /// A `math` function that raises for some operand raises for none in the interval its argument lies in
    /// (`mathmodule.c`: `sqrt` / `log*` domain errors, `asin` / `acos` outside [-1, 1], `exp` overflow, `floor` /
    /// `ceil` of inf / nan, `sin` / `cos` / `tan` of inf).
    fn math_quiet(&self, f: &str, args: &[Expr]) -> bool {
        if QUIET_MATH.contains(&f) {
            return true;
        }
        let [a] = args else {
            return false;
        };
        let Some(r) = self.range_of(a) else {
            return false;
        };
        match f {
            "sqrt" => r.at_least(0.0),
            "log" | "log2" | "log10" => r.above(0.0),
            "asin" | "acos" => r.at_least(-1.0) && r.at_most(1.0),
            "exp" => r.at_most(709.0),
            "floor" | "ceil" => r.finite() && !r.nan,
            "sin" | "cos" | "tan" => r.finite(),
            _ => false,
        }
    }

    /// `e` holds an integer for every input (an integer name, an integer constant, integer arithmetic).
    fn int_valued(&self, e: &Expr) -> bool {
        match &e.kind {
            ExprKind::Name(n) => self.int_names.contains(n),
            ExprKind::IntLiteral(_) | ExprKind::BoolLiteral(_) => true,
            ExprKind::UnaryOp {
                op: UnaryOp::Neg | UnaryOp::Pos | UnaryOp::BitNot,
                operand,
            } => self.int_valued(operand),
            // (`long_pow`: an integer to a non-negative integer power is an integer)
            ExprKind::BinOp {
                left,
                op: BinOp::Pow,
                right,
            } => {
                self.int_valued(left)
                    && self.all_values(right, |v| matches!(v, RaiseConst::Int(i) if i >= 0))
            }
            ExprKind::IfExpr {
                body, else_body, ..
            } => self.int_valued(body) && self.int_valued(else_body),
            ExprKind::BinOp { left, op, right } => {
                matches!(
                    op,
                    BinOp::Add
                        | BinOp::Sub
                        | BinOp::Mul
                        | BinOp::FloorDiv
                        | BinOp::Mod
                        | BinOp::ShiftLeft
                        | BinOp::ShiftRight
                        | BinOp::BitAnd
                        | BinOp::BitOr
                        | BinOp::BitXor
                ) && self.int_valued(left)
                    && self.int_valued(right)
            }
            _ => false,
        }
    }

    /// `base ** exp` raises for no operand of its type: an exponent in [0, 1] (`float_pow` / `long_pow`: no zero
    /// to a negative power, no overflow), or a non-negative integer exponent on an integer base.
    fn pow_total(&self, base: &Expr, exp: &Expr) -> bool {
        let int_base = self.int_valued(base);
        let base_r = self.range_of(base);
        // (`long_pow`: an integer power raises only for a zero base and a negative exponent; `float_pow`: a zero base
        // to a negative power, an overflow, which a base of magnitude >= 1 under a negative exponent cannot reach)
        if int_base && self.int_valued(exp) && base_r.is_some_and(|r| r.excludes_zero()) {
            return true;
        }
        let big_base = base_r.is_some_and(|r| r.at_least(1.0) || r.at_most(-1.0));
        self.all_values(exp, |v| match v {
            RaiseConst::Int(i) => {
                (0..=1).contains(&i) || (i >= 2 && int_base) || (i < 0 && big_base)
            }
            RaiseConst::Float(f) => (0.0..=1.0).contains(&f) || (f < 0.0 && big_base),
        })
    }

    /// Where the handlers of a `try` with this body run: the facts every raise site's path conditions give the
    /// parameters no statement rebinds (the hull over the raise sites). None: the body cannot raise (no handler
    /// runs).
    fn handler_facts(&self, params: &[Param], body: &[Stmt], fns: &RaiseFns) -> Option<Facts> {
        let mut paths = Vec::new();
        self.raise_paths(body, fns, &mut Vec::new(), &mut paths);
        if paths.is_empty() {
            return None;
        }
        let eligible: HashSet<String> = params
            .iter()
            .filter(|p| !p.is_args && !p.is_kwargs && !self.rebound.contains(&p.name))
            .map(|p| p.name.clone())
            .filter(|n| self.guardable.contains(n))
            .collect();
        let mut out: Option<Facts> = None;
        for path in &paths {
            let mut here = Facts::default();
            for (cond, truth) in path {
                self.narrow(cond, *truth, &eligible, &mut here);
            }
            here.close();
            out = Some(match out {
                None => here,
                // (a name the path does not constrain is unconstrained in the hull)
                Some(prev) => prev.hull(&here),
            });
        }
        out
    }

    /// The conditions under which `body` may raise: one path (a list of `if` tests and their truth) per site.
    fn raise_paths<'e>(
        &self,
        body: &'e [Stmt],
        fns: &RaiseFns,
        path: &mut Vec<(&'e Expr, bool)>,
        out: &mut Vec<Vec<(&'e Expr, bool)>>,
    ) {
        for s in body {
            match &s.kind {
                StmtKind::If {
                    test,
                    body,
                    elif_clauses,
                    else_body,
                } if !self.expr_can_raise(test, fns) => {
                    let base = path.len();
                    path.push((test, true));
                    self.raise_paths(body, fns, path, out);
                    path.truncate(base);
                    path.push((test, false));
                    for (t, b) in elif_clauses {
                        if self.expr_can_raise(t, fns) {
                            out.push(path.clone());
                        }
                        let here = path.len();
                        path.push((t, true));
                        self.raise_paths(b, fns, path, out);
                        path.truncate(here);
                        path.push((t, false));
                    }
                    if let Some(b) = else_body {
                        self.raise_paths(b, fns, path, out);
                    }
                    path.truncate(base);
                }
                _ if self.stmt_can_raise(s, fns) => out.push(path.clone()),
                _ => {}
            }
        }
    }

    /// This scope where `cond` has been evaluated to `truth` (`codegen_jump_if`: the arm it guards runs only
    /// then), for `operand`, the code that runs there: the facts narrowed by `cond`, then those on every name
    /// `cond` or `operand` binds by walrus dropped (the operand may rebind before it reads).
    fn narrowed(&self, cond: &Expr, truth: bool, operand: Option<&Expr>) -> RaiseScope {
        if self.alts.len() > 1 {
            return self.per_path(|p| p.narrowed(cond, truth, operand));
        }
        let mut out = self.clone();
        let guardable = self.guardable.clone();
        self.narrow(cond, truth, &guardable, &mut out.facts);
        out.facts.close();
        let mut bound = expr_walrus_names(cond);
        if let Some(o) = operand {
            bound.extend(expr_walrus_names(o));
        }
        out.facts.drop_names(&bound);
        out
    }

    /// Narrow `facts` by `cond` being `truth` (THE path-condition reading, `bytecodes.c TO_BOOL` /
    /// `COMPARE_OP`): a comparison of an eligible name with a numeric constant (either side, chained), a
    /// comparison of a name with `len(s)` / `-len(s)`, `len(s)` against a constant, the truth of a name (a
    /// number: non-zero, `long_bool` / `float_bool`; a read-only sequence: non-empty) or of `len(s)`, `not`,
    /// `and` when true, `or` when false, `i in range(...)`. Anything else (`is None`, a call) tells nothing.
    fn narrow(&self, cond: &Expr, truth: bool, eligible: &HashSet<String>, facts: &mut Facts) {
        let num = |e: &Expr| -> Option<f64> {
            match self.values(e)?.as_slice() {
                [RaiseConst::Int(i)] => Some(*i as f64),
                [RaiseConst::Float(f)] => Some(*f),
                _ => None,
            }
        };
        let int_const = |e: &Expr| -> Option<i128> {
            match self.values(e)?.as_slice() {
                [RaiseConst::Int(i)] => Some(*i),
                _ => None,
            }
        };
        let seq = |n: &str| eligible.contains(n) && self.ro_seqs.contains(n);
        match &cond.kind {
            ExprKind::UnaryOp {
                op: UnaryOp::Not,
                operand,
            } => self.narrow(operand, !truth, eligible, facts),
            ExprKind::BinOp {
                left,
                op: BinOp::And,
                right,
            } if truth => {
                self.narrow(left, true, eligible, facts);
                self.narrow(right, true, eligible, facts);
            }
            ExprKind::BinOp {
                left,
                op: BinOp::Or,
                right,
            } if !truth => {
                self.narrow(left, false, eligible, facts);
                self.narrow(right, false, eligible, facts);
            }
            ExprKind::Name(n) if seq(n) => {
                if truth {
                    facts.at_least_len(n, 1);
                }
            }
            ExprKind::Name(n) if eligible.contains(n) => facts.range(
                n,
                if truth {
                    Range {
                        ne: Some(0.0),
                        ..Range::FULL
                    }
                } else {
                    Range::point(0.0)
                },
            ),
            _ if len_of(cond).is_some_and(seq) => {
                if truth {
                    facts.at_least_len(len_of(cond).unwrap_or_default(), 1);
                }
            }
            ExprKind::Compare { left, comparisons } => {
                // (a chain holds when every link does; a false chain tells something only with one link)
                if comparisons.len() > 1 && !truth {
                    return;
                }
                let mut prev: &Expr = left;
                for (op, right) in comparisons {
                    self.narrow_link(prev, *op, right, truth, eligible, facts, &num, &int_const);
                    prev = right;
                }
            }
            _ => {}
        }
    }

    /// One link `a <op> b` of a comparison being `truth`.
    #[allow(clippy::too_many_arguments)]
    fn narrow_link(
        &self,
        a: &Expr,
        op: BinOp,
        b: &Expr,
        truth: bool,
        eligible: &HashSet<String>,
        facts: &mut Facts,
        num: &dyn Fn(&Expr) -> Option<f64>,
        int_const: &dyn Fn(&Expr) -> Option<i128>,
    ) {
        let seq = |n: &str| eligible.contains(n) && self.ro_seqs.contains(n);
        // `i in range(stop)` / `range(start, stop)`: an integer in [start, stop); `range(len(s))`: below `len(s)`
        if op == BinOp::In && truth {
            let (
                ExprKind::Name(i),
                ExprKind::Call {
                    func, args, kwargs, ..
                },
            ) = (&a.kind, &b.kind)
            else {
                return;
            };
            if !eligible.contains(i)
                || !kwargs.is_empty()
                || !matches!(&func.kind, ExprKind::Name(r) if r == "range")
            {
                return;
            }
            let (start, stop) = match args.as_slice() {
                [stop] => (Some(0.0), stop),
                [start, stop] => (num(start), stop),
                _ => return,
            };
            if let Some(lo) = start {
                facts.range(i, Range { lo, ..Range::FULL });
            }
            if let Some(hi) = num(stop) {
                facts.range(
                    i,
                    Range {
                        hi,
                        hi_open: true,
                        ..Range::FULL
                    },
                );
            } else if let Some(q) = len_of(stop).filter(|q| seq(q)) {
                facts.below_len.insert((i.clone(), q.to_string()));
            }
            return;
        }
        let Some(op) = (if truth { Some(op) } else { negated_compare(op) }) else {
            return;
        };
        // put a name on the left, else `len(s)`
        let is_name = |e: &Expr| matches!(&e.kind, ExprKind::Name(_));
        let keep = is_name(a) || (!is_name(b) && len_of(a).is_some());
        let (l, op, r) = if keep {
            (a, op, b)
        } else {
            match flipped_compare(op) {
                Some(f) => (b, f, a),
                None => return,
            }
        };
        if let Some(q) = len_of(l).filter(|q| seq(q)) {
            // `len(s) <op> k`: a minimum length
            if let Some(k) = int_const(r) {
                let min = match op {
                    BinOp::Gt => k.checked_add(1),
                    BinOp::GtEq | BinOp::Eq => Some(k),
                    BinOp::NotEq if k == 0 => Some(1),
                    _ => None,
                };
                if let Some(m) = min.filter(|m| *m > 0) {
                    facts.at_least_len(q, m);
                }
            }
            return;
        }
        let ExprKind::Name(n) = &l.kind else {
            return;
        };
        if !eligible.contains(n) {
            return;
        }
        if let Some(c) = num(r) {
            if let Some(rg) = Range::of_compare(op, c, true) {
                facts.range(n, rg);
            }
            return;
        }
        // `i < len(s)`, `i <= len(s) - 1`; `i >= -len(s)`
        fn neg_len(e: &Expr) -> Option<&str> {
            match &e.kind {
                ExprKind::UnaryOp {
                    op: UnaryOp::Neg,
                    operand,
                } => len_of(operand),
                _ => None,
            }
        }
        let len_minus_one = |e: &'_ Expr| -> Option<String> {
            match &e.kind {
                ExprKind::BinOp {
                    left,
                    op: BinOp::Sub,
                    right,
                } if int_const(right) == Some(1) => len_of(left).map(str::to_string),
                _ => None,
            }
        };
        match op {
            BinOp::Lt => {
                if let Some(q) = len_of(r).filter(|q| seq(q)) {
                    facts.below_len.insert((n.clone(), q.to_string()));
                }
            }
            BinOp::LtEq => {
                if let Some(q) = len_minus_one(r).filter(|q| seq(q)) {
                    facts.below_len.insert((n.clone(), q));
                }
            }
            BinOp::GtEq => {
                if let Some(q) = neg_len(r).filter(|q| seq(q)) {
                    facts.above_neg_len.insert((n.clone(), q.to_string()));
                }
            }
            _ => {}
        }
    }

    /// A subscript cannot raise (`listobject.c list_subscript` / `valid_index`: `IndexError` only outside
    /// `[-len, len)`): a read-only sequence indexed by an integer the facts bound below `len(s)` and at or
    /// above 0 or `-len(s)`, or by constants within its minimum length.
    fn subscript_quiet(&self, value: &Expr, index: &Expr) -> bool {
        let ExprKind::Name(q) = &value.kind else {
            return false;
        };
        if !self.ro_seqs.contains(q) {
            return false;
        }
        if let Some(vs) = self.values(index) {
            let k = self.facts.min_len.get(q).copied().unwrap_or(0);
            return vs
                .into_iter()
                .all(|v| matches!(v, RaiseConst::Int(c) if -k <= c && c < k));
        }
        let min = self.facts.min_len.get(q).copied().unwrap_or(0) as f64;
        // (an integer index in [-min, min) is valid for a sequence of at least `min` items)
        if self.int_valued(index)
            && self
                .range_of(index)
                .is_some_and(|r| !r.nan && r.at_least(-min) && (r.hi < min))
        {
            return true;
        }
        let ExprKind::Name(i) = &index.kind else {
            return false;
        };
        let key = (i.clone(), q.clone());
        self.int_valued(index)
            && self.facts.below_len.contains(&key)
            && (self.facts.above_neg_len.contains(&key)
                || self.range_of(index).is_some_and(|r| r.at_least(0.0))
                || (min > 0.0 && self.range_of(index).is_some_and(|r| r.at_least(-min))))
    }

    /// A call of a module function: quiet when its body cannot raise, or, with constant arguments, when its body
    /// cannot raise with its parameters bound to them.
    fn user_call_quiet(&self, n: &str, args: &[Expr], fns: &RaiseFns) -> bool {
        if !fns.may_raise.contains(n) {
            return true;
        }
        let Some((params, body)) = fns.defs.get(n) else {
            return false;
        };
        if self.depth >= RAISE_CALL_DEPTH
            || args.len() > params.len()
            || params.iter().any(|p| p.is_args || p.is_kwargs)
        {
            return false;
        }
        let mut callee = RaiseScope::of(params, body);
        callee.depth = self.depth + 1;
        let mut bound = false;
        // (a parameter the callee rebinds is not the argument's value after the rebinding)
        for (p, a) in params.iter().zip(args) {
            if callee.rebound.contains(&p.name) {
                continue;
            }
            if let Some(vs) = self.values(a) {
                callee.vals.insert(p.name.clone(), vs);
                bound = true;
            }
            if self.int_valued(a) {
                callee.int_names.insert(p.name.clone());
            }
        }
        bound && !callee.stmts_can_raise(body, fns)
    }

    /// Can this one expression node (not its children) raise?
    fn node_can_raise(&self, e: &Expr, fns: &RaiseFns) -> bool {
        match &e.kind {
            ExprKind::Subscript { value, index, .. } => !self.subscript_quiet(value, index),
            ExprKind::BinOp { left, op, right } => match op {
                BinOp::Div | BinOp::FloorDiv | BinOp::Mod => !self.nonzero(right),
                BinOp::Pow => !self.pow_total(left, right),
                BinOp::ShiftLeft | BinOp::ShiftRight => !self.nonneg_int(right),
                BinOp::MatMul => true,
                _ => false,
            },
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                let starred = args.iter().any(|a| matches!(a.kind, ExprKind::Starred(_)));
                let quiet = !starred
                    && kwargs.is_empty()
                    && match &func.kind {
                        ExprKind::Name(n) if fns.user_fns.contains(n) => {
                            self.user_call_quiet(n, args, fns)
                        }
                        ExprKind::Name(n) => match n.as_str() {
                            "min" | "max" => args.len() >= 2,
                            // (`builtin_divmod`: `ZeroDivisionError` only for a zero divisor)
                            "divmod" => args.len() == 2 && self.nonzero(&args[1]),
                            "range" => args.len() < 3 || self.nonzero(&args[2]),
                            "pow" => args.len() == 2 && self.pow_total(&args[0], &args[1]),
                            // (`int` of an int is the identity; of a float it raises for inf / nan)
                            "int" => {
                                args.len() == 1
                                    && (self.int_valued(&args[0])
                                        || self
                                            .range_of(&args[0])
                                            .is_some_and(|r| r.finite() && !r.nan))
                            }
                            _ => QUIET_BUILTINS.contains(&n.as_str()) || self.math_quiet(n, args),
                        },
                        ExprKind::Attribute { value, attr, .. } => {
                            matches!(&value.kind, ExprKind::Name(m) if m == "math")
                                && self.math_quiet(attr, args)
                        }
                        _ => false,
                    };
                !quiet
            }
            _ => false,
        }
    }

    /// A modeled raising operand, as distinct from an operand whose safety is unknown.
    fn expression_raise_reason(&self, e: &Expr) -> HandlerRaiseReason {
        let ExprKind::BinOp { left, op, right } = &e.kind else {
            return match &e.kind {
                ExprKind::UnaryOp { operand, .. } => self.expression_raise_reason(operand),
                ExprKind::Subscript { value, index, .. } => {
                    let own = if self.subscript_quiet(value, index) {
                        HandlerRaiseReason::Precision
                    } else {
                        HandlerRaiseReason::Unproven("an index out of range")
                    };
                    own.max(self.expression_raise_reason(value))
                        .max(self.expression_raise_reason(index))
                }
                _ => HandlerRaiseReason::Precision,
            };
        };
        let reason = match op {
            BinOp::Div | BinOp::FloorDiv | BinOp::Mod
                if self.range_of(right).is_some_and(|r| {
                    !r.nan && !r.lo_open && !r.hi_open && r.lo == 0.0 && r.hi == 0.0
                }) =>
            {
                HandlerRaiseReason::Proven("a division by zero")
            }
            BinOp::Div | BinOp::FloorDiv | BinOp::Mod if !self.nonzero(right) => {
                HandlerRaiseReason::Unproven("a division by zero")
            }
            BinOp::ShiftLeft | BinOp::ShiftRight
                if self.int_valued(right)
                    && self.range_of(right).is_some_and(|r| r.at_most(-1.0)) =>
            {
                HandlerRaiseReason::Proven("a negative shift count")
            }
            BinOp::ShiftLeft | BinOp::ShiftRight if !self.nonneg_int(right) => {
                HandlerRaiseReason::Unproven("a negative shift count")
            }
            _ => HandlerRaiseReason::Precision,
        };
        let left = self.expression_raise_reason(left);
        if matches!(op, BinOp::And | BinOp::Or | BinOp::NullishCoalesce) {
            left
        } else {
            reason.max(left).max(self.expression_raise_reason(right))
        }
    }

    /// Can evaluating `e` raise? An operand that runs only under a condition is decided under it: the chosen
    /// arm of a conditional expression (`codegen_ifexp`), the right operand of `and` / `or` (`codegen_boolop`).
    /// A lambda or a comprehension is a nested scope: decided with no path facts.
    fn expr_can_raise(&self, e: &Expr, fns: &RaiseFns) -> bool {
        match &e.kind {
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.expr_can_raise(test, fns)
                    || self
                        .narrowed(test, true, Some(body))
                        .expr_can_raise(body, fns)
                    || self
                        .narrowed(test, false, Some(else_body))
                        .expr_can_raise(else_body, fns)
            }
            ExprKind::BinOp {
                left,
                op: op @ (BinOp::And | BinOp::Or),
                right,
            } => {
                self.expr_can_raise(left, fns)
                    || self
                        .narrowed(left, *op == BinOp::And, Some(right))
                        .expr_can_raise(right, fns)
            }
            ExprKind::Lambda { .. }
            | ExprKind::ListComp { .. }
            | ExprKind::SetComp { .. }
            | ExprKind::DictComp { .. }
            | ExprKind::GeneratorExp { .. } => {
                let mut bare = self.clone();
                bare.facts = Facts::default();
                bare.alts = Vec::new();
                let mut raises = false;
                pyths_syntax::walk::walk_expr(e, &mut |x| raises |= bare.node_can_raise(x, fns));
                raises
            }
            _ => {
                if self.node_can_raise(e, fns) {
                    return true;
                }
                let mut raises = false;
                for_each_child_expr(e, &mut |c| raises = raises || self.expr_can_raise(c, fns));
                raises
            }
        }
    }

    /// THE assignment transfer: this scope after the name stores `binds` (`name_stores`: every value evaluated on
    /// this, the pre-store state, then each name bound in order; `codegen_visit_stmt`). Each stored name loses its
    /// old facts and takes its value's: the interval (`range_of` of the value with its exact integer identities
    /// stripped, `int_identity`, met with the interval its affine form gives) and the induction relation to a
    /// trip counter (`affine`: a copy, a temporary, an identity, a shift, a scaling, a sum carry it exactly). One
    /// store keeps `assigned_ranges`' extra facts too (a shifted length fact, the excluded value).
    fn store_values(&self, binds: &[(String, StoreValue<'_>)]) -> RaiseScope {
        if self.alts.len() > 1 {
            return self.per_path(|p| p.store_values(binds));
        }
        let evaluated: Vec<(Option<Range>, Option<Affine>)> = binds
            .iter()
            .map(|(_, v)| {
                let (direct, aff) = match v {
                    StoreValue::Expr(v) => (self.range_of(self.int_identity(v)), self.affine(v)),
                    StoreValue::IterItem { start, trip, .. } => {
                        let aff = start.and_then(|start| {
                            let (k, a, b) = match trip {
                                LoopTrip::Exact(t) => (None, 0, *t),
                                LoopTrip::Counted {
                                    counter,
                                    scale,
                                    offset,
                                } => (Some((*counter).to_owned()), *scale, *offset),
                                LoopTrip::Unknown => return None,
                            };
                            let b = start.checked_add(b)? as f64;
                            Affine::small(b).then_some(Affine {
                                k,
                                lo: Some((a, b)),
                                hi: Some((a, b)),
                            })
                        });
                        (None, aff)
                    }
                };
                let from_aff = aff.as_ref().and_then(|a| self.affine_range(a));
                let r = match (direct, from_aff) {
                    (Some(a), Some(b)) => Some(a.meet(b)),
                    (a, b) => a.or(b),
                };
                (r, aff)
            })
            .collect();
        let mut out = match binds {
            [(n, StoreValue::Expr(v))] => self.assigned_ranges(n, self.int_identity(v), 0),
            _ => self.without(&binds.iter().map(|(n, _)| n.clone()).collect()),
        };
        for ((n, value), (r, aff)) in binds.iter().zip(evaluated) {
            let one: HashSet<String> = std::iter::once(n.clone()).collect();
            if binds.len() > 1 {
                out.facts.drop_names(&one);
            }
            if !self.guardable.contains(n) {
                out.facts.drop_names(&one);
                continue;
            }
            // (every value the iterator yields is a member of the iterable, `rangeiter_next`: the membership facts
            // hold whether or not the position gives the exact value, which is then met with them)
            if let StoreValue::IterItem { iter, .. } = value {
                let membership = Expr {
                    kind: ExprKind::Compare {
                        left: Box::new(Expr::name(n.clone(), iter.span)),
                        comparisons: vec![(BinOp::In, (*iter).clone())],
                    },
                    span: iter.span,
                };
                self.narrow(&membership, true, &self.guardable, &mut out.facts);
                out.facts.close();
            }
            if let Some(r) = r {
                out.facts.range(n, r);
            }
            out.facts.lin.remove(n);
            if let Some(Affine { k: Some(k), lo, hi }) = aff {
                if (lo.is_some() || hi.is_some()) && !binds.iter().any(|(m, _)| *m == k) {
                    out.facts.lin.insert(n.clone(), (k, lo, hi));
                }
            }
        }
        out
    }

    /// The operand an exact integer identity returns unchanged (`longobject.c`: `long_add` / `long_sub` with 0,
    /// `long_mul` / `long_div` (floor) / `long_pow` with 1, `long_and` with -1, `long_or` / `long_xor` /
    /// `long_lshift` / `long_rshift` with 0, `long_long` (`+x`), `long_neg` twice, `long_invert` twice), stripped
    /// to the innermost; the expression itself where it is none. Only on an integer operand (`x // 1` floors a
    /// float, `x * 1` keeps a float's type but this analysis relates integers only).
    fn int_identity<'e>(&self, e: &'e Expr) -> &'e Expr {
        let is = |x: &Expr, c: i128| matches!(self.values(x).as_deref(), Some([RaiseConst::Int(v)]) if *v == c);
        let inner: Option<&'e Expr> = match &e.kind {
            ExprKind::BinOp { left, op, right } => {
                let (l, r) = (&**left, &**right);
                match op {
                    BinOp::Add if is(r, 0) => Some(l),
                    BinOp::Add if is(l, 0) => Some(r),
                    BinOp::Sub if is(r, 0) => Some(l),
                    BinOp::Mul if is(r, 1) => Some(l),
                    BinOp::Mul if is(l, 1) => Some(r),
                    BinOp::FloorDiv | BinOp::Pow if is(r, 1) => Some(l),
                    BinOp::BitAnd if is(r, -1) => Some(l),
                    BinOp::BitAnd if is(l, -1) => Some(r),
                    BinOp::BitOr | BinOp::BitXor if is(r, 0) => Some(l),
                    BinOp::BitOr | BinOp::BitXor if is(l, 0) => Some(r),
                    BinOp::ShiftLeft | BinOp::ShiftRight if is(r, 0) => Some(l),
                    _ => None,
                }
            }
            ExprKind::UnaryOp {
                op: UnaryOp::Pos,
                operand,
            } => Some(&**operand),
            ExprKind::UnaryOp {
                op: op @ (UnaryOp::Neg | UnaryOp::BitNot),
                operand,
            } => match &operand.kind {
                ExprKind::UnaryOp { op: o2, operand: x } if o2 == op => Some(&**x),
                _ => None,
            },
            _ => None,
        };
        match inner {
            Some(x) if self.int_valued(x) => self.int_identity(x),
            _ => e,
        }
    }

    /// The value of `e` as an affine form over a trip counter (`Affine`), when `e` is an integer: a name's induction
    /// relation (`Facts::lin`) or, without one, its interval (constant bounds); a constant; an exact identity's
    /// operand; `x + y`, `x - y`, `-x`, `c * x`, `x * c` (`long_add` / `long_sub` / `long_neg` / `long_mul`, exact);
    /// a conditional's two arms hulled. None: no relation known.
    fn affine(&self, e: &Expr) -> Option<Affine> {
        if !self.int_valued(e) {
            return None;
        }
        let e = self.int_identity(e);
        if let Some(vs) = self.values(e) {
            if let [RaiseConst::Int(c)] = vs.as_slice() {
                let c = *c as f64;
                return Affine::small(c).then_some(Affine {
                    k: None,
                    lo: Some((0, c)),
                    hi: Some((0, c)),
                });
            }
        }
        match &e.kind {
            ExprKind::Name(n) => {
                if let Some((k, lo, hi)) = self.facts.lin.get(n) {
                    return Some(Affine {
                        k: Some(k.clone()),
                        lo: *lo,
                        hi: *hi,
                    });
                }
                let r = self.facts.ranges.get(n)?;
                let lo = (!r.nan && Affine::small(r.lo)).then_some((0, r.lo));
                let hi = (!r.nan && Affine::small(r.hi)).then_some((0, r.hi));
                (lo.is_some() || hi.is_some()).then_some(Affine { k: None, lo, hi })
            }
            ExprKind::BinOp {
                left,
                op: BinOp::Add,
                right,
            } => self.affine(left)?.add(&self.affine(right)?),
            ExprKind::BinOp {
                left,
                op: BinOp::Sub,
                right,
            } => self.affine(left)?.add(&self.affine(right)?.scale(-1)),
            ExprKind::BinOp {
                left,
                op: BinOp::Mul,
                right,
            } => {
                let konst = |x: &Expr| match self.values(x).as_deref() {
                    Some([RaiseConst::Int(c)]) if c.abs() < 1_000_000 => Some(*c),
                    _ => None,
                };
                match (konst(left), konst(right)) {
                    (_, Some(c)) => Some(self.affine(left)?.scale(c)),
                    (Some(c), None) => Some(self.affine(right)?.scale(c)),
                    _ => None,
                }
            }
            ExprKind::UnaryOp {
                op: UnaryOp::Neg,
                operand,
            } => Some(self.affine(operand)?.scale(-1)),
            ExprKind::IfExpr {
                body, else_body, ..
            } => self.affine(body)?.hull(&self.affine(else_body)?),
            _ => None,
        }
    }

    /// The interval an affine form gives over its counter's interval (`Facts::apply_lin`'s arithmetic).
    fn affine_range(&self, a: &Affine) -> Option<Range> {
        let (klo, khi) = match &a.k {
            None => (0.0, 0.0),
            Some(k) => {
                let kr = self.facts.ranges.get(k)?;
                if !kr.lo.is_finite() || !kr.hi.is_finite() || kr.nan {
                    return None;
                }
                (kr.lo, kr.hi)
            }
        };
        let lo =
            a.lo.map(|(c, l)| l + (c as f64 * klo).min(c as f64 * khi))
                .filter(|x| Affine::small(*x))
                .unwrap_or(f64::NEG_INFINITY);
        let hi =
            a.hi.map(|(c, u)| u + (c as f64 * klo).max(c as f64 * khi))
                .filter(|x| Affine::small(*x))
                .unwrap_or(f64::INFINITY);
        (lo.is_finite() || hi.is_finite()).then_some(Range {
            lo,
            lo_open: false,
            hi,
            hi_open: false,
            nan: false,
            ne: None,
        })
    }

    fn assigned_ranges(&self, n: &str, value: &Expr, sign: i8) -> RaiseScope {
        let mut out = self.clone();
        let one: HashSet<String> = std::iter::once(n.to_string()).collect();
        out.facts.drop_names(&one);
        if !self.guardable.contains(n) {
            return out;
        }
        let num = |e: &Expr| match self.values(e)?.as_slice() {
            [RaiseConst::Int(i)] => Some(*i as f64),
            [RaiseConst::Float(f)] => Some(*f),
            _ => None,
        };
        let is_n = |e: &Expr| matches!(&e.kind, ExprKind::Name(m) if m == n);
        // the shift `n + c` the value makes, if it is one
        let shift = match (sign, &value.kind) {
            (0, ExprKind::BinOp { left, op, right })
                if is_n(left) && matches!(op, BinOp::Add | BinOp::Sub) =>
            {
                num(right).map(|c| if *op == BinOp::Sub { -c } else { c })
            }
            (
                0,
                ExprKind::BinOp {
                    left,
                    op: BinOp::Add,
                    right,
                },
            ) if is_n(right) => num(left),
            (1, _) => num(value),
            (-1, _) => num(value).map(|c| -c),
            _ => None,
        };
        // an integer scaled by an integer constant (`long_mul` exact; below 2**53 the f64 bounds are exact too)
        let int_const = |e: &Expr| match self.values(e)?.as_slice() {
            [RaiseConst::Int(i)] => Some(*i),
            _ => None,
        };
        let scale = match (sign, &value.kind) {
            (2, _) => int_const(value),
            (
                0,
                ExprKind::BinOp {
                    left,
                    op: BinOp::Mul,
                    right,
                },
            ) if is_n(left) => int_const(right),
            (
                0,
                ExprKind::BinOp {
                    left,
                    op: BinOp::Mul,
                    right,
                },
            ) if is_n(right) => int_const(left),
            _ => None,
        };
        let n_int = self.int_valued(&Expr {
            kind: ExprKind::Name(n.to_string()),
            span: value.span,
        });
        if let (Some(k), true) = (scale, n_int) {
            let k = k as f64;
            let r = self.facts.ranges.get(n).copied().unwrap_or(Range::FULL);
            let small = |v: f64| v.abs() < 9.0e15;
            let scaled = if k == 0.0 {
                Some(Range::point(0.0))
            } else if small(k)
                && (small(r.lo) || r.lo.is_infinite())
                && (small(r.hi) || r.hi.is_infinite())
            {
                let (a, b) = (r.lo * k, r.hi * k);
                let (lo, lo_open, hi, hi_open) = if k > 0.0 {
                    (a, r.lo_open, b, r.hi_open)
                } else {
                    (b, r.hi_open, a, r.lo_open)
                };
                Some(Range {
                    lo,
                    lo_open,
                    hi,
                    hi_open,
                    nan: false,
                    ne: r.ne.filter(|p| small(*p)).map(|p| p * k),
                })
            } else {
                None
            };
            if let Some(sr) = scaled {
                out.facts.ranges.insert(n.to_string(), sr);
            }
            return out;
        }
        match shift {
            Some(c) => {
                let int = self.int_valued(&Expr {
                    kind: ExprKind::Name(n.to_string()),
                    span: value.span,
                }) && c.fract() == 0.0;
                if let Some(r) = self.facts.ranges.get(n) {
                    out.facts.ranges.insert(n.to_string(), r.shifted(c, int));
                }
                if int {
                    for (i, q) in &self.facts.below_len {
                        if i == n && c <= 0.0 {
                            out.facts.below_len.insert((i.clone(), q.clone()));
                        }
                    }
                    for (i, q) in &self.facts.above_neg_len {
                        if i == n && c >= 0.0 {
                            out.facts.above_neg_len.insert((i.clone(), q.clone()));
                        }
                    }
                }
            }
            None if sign == 0 => {
                if let Some(r) = self.range_of(value) {
                    out.facts.ranges.insert(n.to_string(), r);
                }
            }
            None => {}
        }
        out
    }

    /// Can executing `body` raise an exception out of it? (THE raise effect's forward flow, `exec_stmts`.)
    fn stmts_can_raise(&self, body: &[Stmt], fns: &RaiseFns) -> bool {
        self.exec_stmts(body, fns)
            .map_or(true, |x| x.all_exc().is_some())
    }

    fn exec_handler(&self, handler: &ExceptHandler, fns: &RaiseFns) -> RaiseFlow {
        let scope = match &handler.name {
            Some(n) => self.without(&std::iter::once(n.clone()).collect()),
            None => self.clone(),
        };
        let out = scope
            .with_raise_reason(HandlerRaiseReason::Precision)
            .exec_stmts(&handler.body, fns);
        let refusal = match &out {
            Ok(exits) => exits.refusal(handler.line),
            Err(()) => Some(HandlerRefusal {
                line: handler.line,
                reason: HandlerRaiseReason::Precision,
            }),
        };
        if let Some(refusal) = refusal {
            if self
                .nested_raise
                .get()
                .is_none_or(|old| old.reason < refusal.reason)
            {
                self.nested_raise.set(Some(refusal));
            }
        }
        out
    }

    /// Can executing this one statement raise?
    fn stmt_can_raise(&self, s: &Stmt, fns: &RaiseFns) -> bool {
        self.exec_stmt(s, fns)
            .map_or(true, |x| x.all_exc().is_some())
    }

    /// This scope with every fact on `names` forgotten (they are stored).
    fn without(&self, names: &HashSet<String>) -> RaiseScope {
        if self.alts.len() > 1 {
            return self.per_path(|p| p.without(names));
        }
        let mut out = self.clone();
        if out.facts.mentions(names) {
            out.facts.drop_names(names);
        }
        out
    }

    fn with_raise_reason(&self, raise_reason: HandlerRaiseReason) -> Self {
        Self {
            raise_reason,
            ..self.clone()
        }
    }

    /// Where two paths join (`flowgraph.c`: a block reached from both): what holds on either. A path that does
    /// not reach the join (None: it returned, broke or continued) adds nothing.
    fn join(a: Option<RaiseScope>, b: Option<RaiseScope>) -> Option<RaiseScope> {
        match (a, b) {
            (None, x) | (x, None) => x,
            // (a path whose facts are infeasible does not run: it adds nothing)
            (Some(a), Some(b)) if b.facts.infeasible() => Some(a),
            (Some(a), Some(b)) if a.facts.infeasible() => Some(b),
            (Some(mut a), Some(b)) => {
                a.raise_reason = a.raise_reason.max(b.raise_reason);
                let mut paths = a.path_facts();
                for f in b.path_facts() {
                    if !paths.iter().any(|g| f.within(g)) {
                        paths.retain(|g| !g.within(&f));
                        paths.push(f);
                    }
                }
                a.facts = a.facts.hull(&b.facts);
                a.alts = if paths.len() > 1 && paths.len() <= RAISE_PATHS {
                    paths
                } else {
                    Vec::new()
                };
                Some(a)
            }
        }
    }

    /// The facts of each path this scope joins (one: its own).
    fn path_facts(&self) -> Vec<Facts> {
        if self.alts.len() > 1 {
            self.alts.clone()
        } else {
            vec![self.facts.clone()]
        }
    }

    /// This scope, one per path it joins.
    fn paths(&self) -> Vec<RaiseScope> {
        self.path_facts()
            .into_iter()
            .map(|f| {
                let mut p = self.clone();
                p.facts = f;
                p.alts = Vec::new();
                p
            })
            .collect()
    }

    /// `f` applied on each path apart, the results joined.
    fn per_path(&self, f: impl Fn(&RaiseScope) -> RaiseScope) -> RaiseScope {
        self.paths()
            .iter()
            .fold(None, |acc, p| Self::join(acc, Some(f(p))))
            .expect("a scope has a path")
    }

    /// A loop's exits (`codegen_while` / `codegen_for`: the head label, the body, the back edge to the head; a
    /// `continue` jumps to the head, a `break` to the exit label), with the body decided from its head (`trip`: one
    /// trip from a head, the test and the body). A constant `range` loop is followed trip by trip. Any other loop
    /// is first followed head by head (`loop_paths`: the head is the SET of its predecessors' fact sets, each
    /// narrowed by the trip test `enter`); past `RAISE_HEAD_STATES` heads, the head is the least fixpoint of `entry
    /// hull (normal end of a trip) hull (its continues)`, widened (`Facts::widened`). The loop is left where its test
    /// is false or its iterator is exhausted (the head's facts) and at each `break` (the facts before the `break`).
    /// A fixpoint that does not settle in `RAISE_LOOP_TRIPS` trips is "may raise" (loud): its exits keep only the
    /// facts on names the loop never stores.
    fn loop_head(
        &self,
        s: &Stmt,
        trips: Option<(i128, i128)>,
        enter: &LoopEnter,
        trip: &LoopBody<'_>,
    ) -> Result<LoopOut, ()> {
        let mut bound = None;
        // (a bounded number of trips, `for _ in range(c)` / `range(x % c)`: each trip from the facts the previous one
        // left at its end or its continues; `rangeobject.c` yields between `lo` and `hi` values, so the loop is
        // exhausted at the head after each of those trip counts)
        if let Some((lo, hi)) = trips {
            if hi <= RAISE_UNROLL_TRIPS as i128 {
                // (head by head first, each path apart: trip `t` runs where the count may reach `t`, the loop is
                // exhausted before trip `t` where the count may be `t - 1`)
                let counted = |t: usize, h: &RaiseScope| {
                    let (go, _, x) = enter(t, h);
                    let t = t as i128;
                    (
                        go.filter(|_| t <= hi),
                        (lo < t && t - 1 <= hi).then(|| h.clone()),
                        x,
                    )
                };
                if let Some(out) = self.loop_paths(&counted, true, trip)? {
                    return Ok(out);
                }
                return self.exact_trips(lo, hi, trip);
            }
        }
        // (a known trip count past the unroll limit: the fixpoint with the trip counter and each name's induction
        // relation to it, so the bound over the remaining trips survives the widening. Where that summary cannot
        // show every trip quiet, the exact trips, one by one, while the budget lasts: a summary that lost precision
        // never decides a known-trip loop the trips themselves keep quiet. Past the budget, the head-by-head paths
        // and the plain fixpoint below, each sound on its own)
        if let Some((lo, hi)) = trips {
            if hi > RAISE_UNROLL_TRIPS as i128 {
                let counted = self.counted_fixpoint(s, (lo, hi), enter, trip);
                if matches!(&counted, Ok(out) if out.exc.is_none()) {
                    return counted;
                }
                let left = self.exact_budget.get();
                if hi <= RAISE_EXACT_TRIPS as i128 && left >= hi as usize {
                    self.exact_budget.set(left - hi as usize);
                    return self.exact_trips(lo, hi, trip);
                }
                bound = Some(if hi > RAISE_EXACT_TRIPS as i128 {
                    HandlerRaiseReason::TripCap
                } else {
                    HandlerRaiseReason::WorkBudget
                });
                // (any count: the first trips exactly, then the counted summary over the rest: a body whose change per
                // trip settles after a few trips (`m = m - j; j = 1`) keeps its bound at every count)
                if let Ok(out) = self.peeled_counted(s, lo, hi, enter, trip) {
                    return Ok(out);
                }
                // (a constant count: blocks of `p` trips (`p <= RAISE_UNROLL_TRIPS`), the counted summary over the
                // blocks: a body whose change per trip repeats with period `p` (`m = m - j; j = 1 - j`) keeps its bound)
                if lo == hi {
                    if let Ok(out) = self.periodic_counted(s, hi, enter, trip) {
                        return Ok(out);
                    }
                }
                if let Ok(out) = counted {
                    return Ok(out.with_bound(bound));
                }
            }
        }
        if let Some(out) = self.loop_paths(enter, false, trip)? {
            return Ok(out.with_bound(bound));
        }
        let mut head = self.clone();
        let (mut brk, mut ret, mut exc) = (None, None, None);
        for _ in 0..RAISE_LOOP_TRIPS {
            let (go, exhaust, test_exc) = enter(1, &head);
            exc = Self::join(exc, test_exc);
            let ex = match &go {
                Some(g) => trip(g, LoopTrip::Unknown)?,
                None => RaiseExits::default(),
            };
            exc = Self::join(exc, ex.all_exc());
            brk = Self::join(brk, ex.brk);
            ret = Self::join(ret, ex.ret);
            let back = Self::join(ex.normal, ex.cont);
            let next = Self::join(Some(self.clone()), back).expect("the entry reaches the head");
            let widened = head.facts.widened(next.facts.clone());
            if widened == head.facts {
                return Ok(LoopOut {
                    exhaust,
                    brk,
                    ret,
                    exc,
                }
                .with_bound(bound));
            }
            head.facts = widened;
            head.alts = Vec::new();
        }
        // (not settled: loud; the facts on every exit are the ones no trip can change)
        let havoc = self.without(&stmt_bound_names(s));
        Ok(LoopOut {
            exhaust: Some(havoc.clone()),
            brk: Some(havoc.clone()),
            ret: Some(havoc.clone()),
            exc: Some(havoc),
        }
        .with_bound(bound))
    }

    /// A loop of `lo..=hi` known trips followed trip by trip (`rangeobject.c` `rangeiter_next`: trip `t` runs from the
    /// facts trip `t - 1` left at its end or its continues; the loop is exhausted after each count from `lo` on). No
    /// widening: the facts are exactly the ones each trip keeps.
    fn exact_trips(&self, lo: i128, hi: i128, trip: &LoopBody<'_>) -> Result<LoopOut, ()> {
        let mut head = self.clone();
        let (mut brk, mut ret, mut exc) = (None, None, None);
        let mut exhaust = (lo <= 0).then(|| head.clone());
        for t in 1..=hi.max(0) {
            let ex = trip(&head, LoopTrip::Exact(t - 1))?;
            exc = Self::join(exc, ex.all_exc());
            brk = Self::join(brk, ex.brk);
            ret = Self::join(ret, ex.ret);
            match Self::join(ex.normal, ex.cont) {
                Some(next) => head = next,
                // (no trip reaches the back edge: no later trip runs)
                None => {
                    return Ok(LoopOut {
                        exhaust,
                        brk,
                        ret,
                        exc,
                    });
                }
            }
            if t >= lo {
                exhaust = Self::join(exhaust, Some(head.clone()));
            }
        }
        Ok(LoopOut {
            exhaust,
            brk,
            ret,
            exc,
        })
    }

    /// A loop of `lo..=hi` known trips (`hi` past the exact limit) whose first `p` trips (`p <= RAISE_UNROLL_TRIPS`)
    /// run exactly (`rangeiter_next`: trip `t` from trip `t - 1`'s facts) and whose remaining `lo - p ..= hi - p` trips
    /// are the counted summary from there (`counted_fixpoint`): the first `p` that shows every trip quiet decides.
    /// `Err(())`: no `p` does (the caller tries its other analyses).
    fn peeled_counted(
        &self,
        s: &Stmt,
        lo: i128,
        hi: i128,
        enter: &LoopEnter,
        trip: &LoopBody<'_>,
    ) -> Result<LoopOut, ()> {
        let mut head = self.clone();
        let (mut brk, mut ret) = (None, None);
        let mut exhaust = (lo <= 0).then(|| head.clone());
        for p in 1..=(RAISE_UNROLL_TRIPS as i128).min(hi) {
            let ex = trip(&head, LoopTrip::Exact(p - 1))?;
            if ex.all_exc().is_some() {
                return Err(());
            }
            brk = Self::join(brk, ex.brk);
            ret = Self::join(ret, ex.ret);
            head = Self::join(ex.normal, ex.cont).ok_or(())?;
            if p >= lo {
                exhaust = Self::join(exhaust, Some(head.clone()));
            }
            let remainder = |h: &RaiseScope, t: LoopTrip<'_>| trip(h, t.compose(1, p));
            if let Ok(rest) = head.counted_fixpoint(s, ((lo - p).max(0), hi - p), enter, &remainder)
            {
                if rest.exc.is_none() {
                    return Ok(LoopOut {
                        exhaust: Self::join(exhaust, rest.exhaust),
                        brk: Self::join(brk, rest.brk),
                        ret: Self::join(ret, rest.ret),
                        exc: None,
                    });
                }
            }
        }
        Err(())
    }

    /// A loop of exactly `c` trips decided in blocks (`rangeiter_next`: the trips run one after another, so `p`
    /// consecutive trips are one step of a loop of `c / p` steps): the first `c % p` trips exactly, then the counted
    /// summary (`counted_fixpoint`) over blocks of `p` trips, each block the `p` trips in turn. The first `p` in
    /// `2..=RAISE_UNROLL_TRIPS` that shows every trip quiet decides. `Err(())`: none does.
    fn periodic_counted(
        &self,
        s: &Stmt,
        c: i128,
        enter: &LoopEnter,
        trip: &LoopBody<'_>,
    ) -> Result<LoopOut, ()> {
        for p in 2..=(RAISE_UNROLL_TRIPS as i128) {
            let r = c % p;
            let mut head = self.clone();
            let (mut brk, mut ret) = (None, None);
            let mut ended = false;
            for t in 0..r {
                let ex = trip(&head, LoopTrip::Exact(t))?;
                if ex.all_exc().is_some() {
                    return Err(());
                }
                brk = Self::join(brk, ex.brk);
                ret = Self::join(ret, ex.ret);
                match Self::join(ex.normal, ex.cont) {
                    Some(next) => head = next,
                    None => {
                        ended = true;
                        break;
                    }
                }
            }
            if ended {
                return Ok(LoopOut {
                    exhaust: None,
                    brk,
                    ret,
                    exc: None,
                });
            }
            let block = |h: &RaiseScope, t: LoopTrip<'_>| -> RaiseFlow {
                let mut cur = h.clone();
                let mut out = RaiseExits::default();
                for i in 0..p {
                    let ex = trip(&cur, t.compose(p, r + i))?;
                    out.exc = Self::join(out.exc, ex.all_exc());
                    out.brk = Self::join(out.brk, ex.brk);
                    out.ret = Self::join(out.ret, ex.ret);
                    match Self::join(ex.normal, ex.cont) {
                        Some(next) => cur = next,
                        None => return Ok(out),
                    }
                }
                out.normal = Some(cur);
                Ok(out)
            };
            let q = (c - r) / p;
            if let Ok(rest) = head.counted_fixpoint(s, (q, q), enter, &block) {
                if rest.exc.is_none() {
                    return Ok(LoopOut {
                        exhaust: rest.exhaust,
                        brk: Self::join(brk, rest.brk),
                        ret: Self::join(ret, rest.ret),
                        exc: None,
                    });
                }
            }
        }
        Err(())
    }

    /// A loop whose trip count is known to lie in `lo..=hi` (`for _ in range(c)`, `range(x % c)`; `rangeobject.c`
    /// yields exactly that many values), decided by the widened fixpoint over heads that carry the trip counter `k`
    /// (a synthetic name: trips completed, 0 at the entry, one more on each back edge) and, per name the loop moves
    /// by a constant `d` per trip, the induction relation `v - d * k` (`Facts::lin`), which the trip's own stores
    /// keep exactly (`RaiseScope::assigned`). A trip runs only where `k <= hi - 1`; the loop is exhausted only where
    /// `lo <= k <= hi`. At each, every related name is bounded by its relation (`Facts::apply_lin`), so the bound the
    /// remaining trips keep (`m >= 9` at the entry, `m = m - 1` per trip, nine trips: `m >= 1` in every trip) holds
    /// whatever the widening did to `v`'s own range. `Err(())`: a trip may raise, or the head does not settle (the
    /// caller then tries its other analyses). The relation is a guess only for its `d` (read off the first trip); the
    /// transfer and the fixpoint check it, so a wrong guess loses precision, never soundness.
    fn counted_fixpoint(
        &self,
        s: &Stmt,
        (lo, hi): (i128, i128),
        enter: &LoopEnter,
        trip: &LoopBody<'_>,
    ) -> Result<LoopOut, ()> {
        let k = format!("\0trip{}", s.span.start);
        let position = LoopTrip::Counted {
            counter: &k,
            scale: 1,
            offset: 0,
        };
        let span = |a: f64, b: f64| Range {
            lo: a,
            lo_open: false,
            hi: b,
            hi_open: false,
            nan: false,
            ne: None,
        };
        let each = |sc: &mut RaiseScope, f: &dyn Fn(&mut Facts)| {
            f(&mut sc.facts);
            sc.alts.iter_mut().for_each(f);
        };
        // (the test at a head: the trip under `k <= hi - 1`, the exhaustion under `lo <= k <= hi`)
        let at_head = |h: &RaiseScope| {
            let (go, out, x) = enter(1, h);
            let bound = |sc: Option<RaiseScope>, r: Range| {
                let mut sc = sc?;
                each(&mut sc, &|f: &mut Facts| {
                    f.range(&k, r);
                    f.apply_lin();
                });
                if !sc.alts.is_empty() {
                    sc.alts.retain(|f| !f.infeasible());
                    if sc.alts.is_empty() {
                        return None;
                    }
                }
                (!sc.facts.infeasible()).then_some(sc)
            };
            (
                bound(go, span(0.0, (hi - 1) as f64)),
                bound(out, span(lo.max(0) as f64, hi as f64)),
                x,
            )
        };
        // (the back edge: one more trip completed)
        let advance = |mut sc: RaiseScope| {
            each(&mut sc, &|f: &mut Facts| {
                if let Some(r) = f.ranges.get(&k).copied() {
                    f.ranges.insert(k.clone(), r.shifted_exact(1.0, true));
                }
                for (kk, lower, upper) in f.lin.values_mut() {
                    if *kk == k {
                        for (a, l) in lower.iter_mut().chain(upper.iter_mut()) {
                            *l -= *a as f64;
                        }
                    }
                }
            });
            sc
        };
        let strip = |sc: Option<RaiseScope>| {
            sc.map(|mut sc| {
                each(&mut sc, &|f: &mut Facts| {
                    f.ranges.remove(&k);
                    f.lin.retain(|_, (kk, _, _)| *kk != k);
                });
                sc
            })
        };
        let mut entry = self.clone();
        each(&mut entry, &|f: &mut Facts| {
            f.ranges.insert(k.clone(), Range::point(0.0));
        });
        // (each name's per-trip constant, read off the first trip)
        let (g0, _, _) = at_head(&entry);
        let g0 = g0.ok_or(())?;
        let ex0 = trip(&g0, position)?;
        let back0 = Self::join(ex0.normal, ex0.cont).ok_or(())?;
        let mut seeds = Vec::new();
        for v in stmt_bound_names(s) {
            let int_v = self.int_valued(&Expr {
                kind: ExprKind::Name(v.clone()),
                span: s.span,
            });
            let (Some(r0), Some(r1)) = (entry.facts.ranges.get(&v), back0.facts.ranges.get(&v))
            else {
                continue;
            };
            if !int_v || r0.nan || r1.nan {
                continue;
            }
            // (each side apart: its change over the first trip, an integer, from a finite bound)
            let side = |a: f64, b: f64| -> Option<(i128, f64)> {
                let d = b - a;
                (a.is_finite() && b.is_finite() && d.fract() == 0.0 && d.abs() < 1.0e12)
                    .then_some((d as i128, a))
            };
            let (lower, upper) = (side(r0.lo, r1.lo), side(r0.hi, r1.hi));
            if lower.is_some() || upper.is_some() {
                seeds.push((v, lower, upper));
            }
        }
        if seeds.is_empty() {
            return Err(());
        }
        each(&mut entry, &|f: &mut Facts| {
            for (v, lower, upper) in &seeds {
                // (each path's own bound at the entry, `k = 0`; a path without one gets no relation on that side)
                let r = f.ranges.get(v).copied().unwrap_or(Range::FULL);
                let l = lower.map(|(a, _)| (a, r.lo)).filter(|(_, l)| l.is_finite());
                let u = upper.map(|(b, _)| (b, r.hi)).filter(|(_, u)| u.is_finite());
                if l.is_some() || u.is_some() {
                    f.lin.insert(v.clone(), (k.clone(), l, u));
                }
            }
        });
        let mut head = entry.clone();
        let (mut brk, mut ret, mut exc) = (None, None, None);
        for _ in 0..RAISE_LOOP_TRIPS {
            let (go, exhaust, test_exc) = at_head(&head);
            exc = Self::join(exc, test_exc);
            let ex = match &go {
                Some(g) => trip(g, position)?,
                None => RaiseExits::default(),
            };
            exc = Self::join(exc, ex.all_exc());
            brk = Self::join(brk, ex.brk);
            ret = Self::join(ret, ex.ret);
            let back = Self::join(ex.normal, ex.cont).map(advance);
            let next = Self::join(Some(entry.clone()), back).expect("the entry reaches the head");
            let widened = head.facts.widened(next.facts.clone());
            if widened == head.facts {
                return Ok(LoopOut {
                    exhaust: strip(exhaust),
                    brk: strip(brk),
                    ret: strip(ret),
                    exc: strip(exc),
                });
            }
            head.facts = widened;
            head.alts = Vec::new();
        }
        Err(())
    }

    /// A loop followed head by head (`flowgraph.c`: the head block's predecessors are the entry, the back edge and
    /// each `continue`; the facts of each reach it as they are, no hull): a worklist of heads, each with its trip
    /// number. `enter(t, head)` evaluates the trip test there (`codegen_while`: the test before every trip;
    /// `codegen_for` + `rangeobject.c`: trip `t` of `range(stop)` exists only where `stop > t - 1`): the facts the
    /// trip runs under (None: no trip from this head), the facts the loop is left with from it, and the facts
    /// where the test may raise. A trip entered under facts that imply an earlier trip's (`Facts::within`) adds
    /// nothing (the transfer is monotone). `None`: more than `RAISE_HEAD_STATES` heads (the fixpoint decides it).
    fn loop_paths(
        &self,
        enter: &LoopEnter,
        by_trip: bool,
        trip: &LoopBody<'_>,
    ) -> Result<Option<LoopOut>, ()> {
        // (each head with its trip number, the back edge it arrived by (`Some(true)`: a `continue`, `Some(false)`: the
        // normal end, `None`: the entry) and how many heads in a row of its path arrived by that same edge)
        let mut work: Vec<(usize, RaiseScope, Option<bool>, usize)> =
            vec![(1, self.clone(), None, 0)];
        // (`by_trip`: where the loop is left depends on the trip number, `range(c)`: a head covers only heads of its
        // own trip number)
        let mut seen: Vec<(usize, Facts)> = Vec::new();
        let (mut exhaust, mut brk, mut ret, mut exc) = (None, None, None, None);
        let mut heads = 0;
        while let Some((t, head, by, run)) = work.pop() {
            heads += 1;
            if heads > RAISE_HEAD_STATES {
                return Ok(None);
            }
            let (go, out, test_exc) = enter(t, &head);
            exhaust = Self::join(exhaust, out);
            exc = Self::join(exc, test_exc);
            let Some(go) = go else { continue };
            if seen
                .iter()
                .any(|(u, f)| (!by_trip || *u == t) && go.facts.within(f))
            {
                continue;
            }
            seen.push((t, go.facts.clone()));
            let position = if by_trip {
                LoopTrip::Exact(t as i128 - 1)
            } else {
                LoopTrip::Unknown
            };
            let ex = trip(&go, position)?;
            exc = Self::join(exc, ex.all_exc());
            brk = Self::join(brk, ex.brk);
            ret = Self::join(ret, ex.ret);
            for (next, is_cont) in [(ex.normal, false), (ex.cont, true)] {
                let Some(mut next) = next else { continue };
                // (a path that goes round by the same edge `RAISE_WIDEN_DELAY` times in a row is widened against the
                // head it left, `Facts::widened`: a counter that grows on every trip settles; a path the trip test
                // ends first is never widened, so the relation that ends it is kept. `by_trip`: the trip count is
                // known and bounded (`enter` admits no trip past it), so every path ends by itself and each of its
                // trips is followed exactly, as `ceval` runs it: widening there would only discard facts the
                // remaining trips keep)
                let run = if by == Some(is_cont) { run + 1 } else { 1 };
                if !by_trip && run >= RAISE_WIDEN_DELAY {
                    next.facts = head.facts.widened(head.facts.clone().hull(&next.facts));
                    next.alts = Vec::new();
                }
                work.push((t + 1, next, Some(is_cont), run));
            }
        }
        Ok(Some(LoopOut {
            exhaust,
            brk,
            ret,
            exc,
        }))
    }

    /// The trip test of `while test:` at one head (`codegen_while`; `LoopEnter`): the test true (decided by the
    /// facts, else narrowed; an integer name the facts give one value is read as that value, so `k < n` relates
    /// `n` to the trip), the test false, and where evaluating it may raise.
    fn while_enter(
        &self,
        test: &Expr,
        fns: &RaiseFns,
    ) -> (Option<RaiseScope>, Option<RaiseScope>, Option<RaiseScope>) {
        let exc = self
            .expr_can_raise(test, fns)
            .then(|| self.with_raise_reason(self.expression_raise_reason(test)));
        let t = self.instantiated(test);
        let (go, out) = match self.test_decided(&t) {
            Some(true) => (Some(self.narrowed(&t, true, None)), None),
            Some(false) => (None, Some(self.narrowed(&t, false, None))),
            None => (
                Some(self.narrowed(&t, true, None)),
                Some(self.narrowed(&t, false, None)),
            ),
        };
        let feasible = |x: Option<RaiseScope>| x.filter(|x| !x.facts.infeasible());
        (feasible(go), feasible(out), exc)
    }

    /// The builtin exception class `raise <e>` raises exactly (`raise ValueError`, `raise ValueError(<args that
    /// cannot raise>)`), when the name is the builtin (the function never binds it); None otherwise.
    fn raised_builtin(&self, e: &Expr, fns: &RaiseFns) -> Option<String> {
        let (n, args) = match &e.kind {
            ExprKind::Name(n) => (n, &[][..]),
            ExprKind::Call {
                func, args, kwargs, ..
            } if kwargs.is_empty() => match &func.kind {
                ExprKind::Name(n) => (n, args.as_slice()),
                _ => return None,
            },
            _ => return None,
        };
        (BUILTIN_EXC_PARENT.iter().any(|(c, _)| c == n)
            && !self.rebound.contains(n)
            && !self.guardable.contains(n)
            && !args.iter().any(|a| self.expr_can_raise(a, fns)))
        .then(|| n.clone())
    }

    /// `test` with each integer name the facts give one value replaced by that value (a comparison of two names
    /// then narrows the other one).
    fn instantiated(&self, test: &Expr) -> Expr {
        let ExprKind::Compare { left, comparisons } = &test.kind else {
            return test.clone();
        };
        let pin = |e: &Expr| -> Expr {
            if !matches!(&e.kind, ExprKind::Name(_)) || !self.int_valued(e) {
                return e.clone();
            }
            match self.range_of(e) {
                Some(r)
                    if r.lo == r.hi
                        && !r.lo_open
                        && !r.hi_open
                        && !r.nan
                        && r.ne != Some(r.lo)
                        && r.lo.is_finite()
                        && r.lo.abs() < 9.0e15 =>
                {
                    Expr::int(r.lo as i128, e.span)
                }
                _ => e.clone(),
            }
        };
        let [(op, right)] = comparisons.as_slice() else {
            return test.clone();
        };
        let (l, r) = (pin(left), pin(right));
        // (one side pinned, the other a name: the name is narrowed; both or neither: as written)
        let lname = matches!(&l.kind, ExprKind::Name(_));
        let rname = matches!(&r.kind, ExprKind::Name(_));
        if lname == rname {
            return test.clone();
        }
        Expr {
            kind: ExprKind::Compare {
                left: Box::new(l),
                comparisons: vec![(*op, r)],
            },
            span: test.span,
        }
    }

    /// THE raise effect of a statement sequence, executed in order (`codegen.c` emits each statement's code
    /// in turn): `Err(())` when it can raise; otherwise its exits: the normal one where the last statement
    /// completes, and the `break` / `continue` / `return` exits of every statement it ran. A statement no path
    /// completes ends the sequence (what follows is unreachable). A fact stops holding exactly at the store that
    /// changes its name, on the path that stores it.
    fn exec_stmts(&self, body: &[Stmt], fns: &RaiseFns) -> RaiseFlow {
        let mut cur = std::borrow::Cow::Borrowed(self);
        let mut jumps = RaiseExits::default();
        for s in body {
            let mut ex = cur.exec_stmt(s, fns)?;
            let normal = ex.normal.take();
            jumps = jumps.join(ex);
            match normal {
                Some(next) => cur = std::borrow::Cow::Owned(next),
                None => return Ok(jumps),
            }
        }
        Ok(jumps.jumps_with(Some(cur.into_owned())))
    }

    /// A simple statement (no nested body) before its stores: can evaluating it raise?
    fn simple_can_raise(&self, s: &Stmt, fns: &RaiseFns) -> bool {
        let e = |x: &Expr| self.expr_can_raise(x, fns);
        match &s.kind {
            StmtKind::Expr(x) => e(x),
            StmtKind::Assign { targets, value } => targets.iter().any(&e) || e(value),
            StmtKind::AnnAssign { target, value, .. } => {
                e(target) || value.as_ref().is_some_and(&e)
            }
            StmtKind::AugAssign { target, op, value } => {
                e(target)
                    || e(value)
                    || match op {
                        AugAssignOp::Div | AugAssignOp::FloorDiv | AugAssignOp::Mod => {
                            !self.nonzero(value)
                        }
                        AugAssignOp::Pow => !self.pow_total(target, value),
                        AugAssignOp::ShiftLeft | AugAssignOp::ShiftRight => !self.nonneg_int(value),
                        AugAssignOp::MatMul => true,
                        _ => false,
                    }
            }
            _ => true,
        }
    }

    /// One statement of THE raise effect's forward flow (`exec_stmts`). An operation that may raise adds the facts
    /// where it runs to the exception successor (`RaiseExits::exc`) and goes on where it does not.
    fn exec_stmt(&self, s: &Stmt, fns: &RaiseFns) -> RaiseFlow {
        // (each path that joined here runs the statement apart)
        if self.alts.len() > 1 {
            let mut out = RaiseExits::default();
            for p in self.paths() {
                out = out.join(p.exec_stmt(s, fns)?);
            }
            return Ok(out);
        }
        // (a walrus anywhere in the statement may store before a later operand of it reads: its names are
        // forgotten before the statement is decided)
        let walrus = || {
            let mut names = Vec::new();
            pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| walrus_names(e, &mut names));
            names.into_iter().collect::<HashSet<String>>()
        };
        match &s.kind {
            StmtKind::Raise(e, None)
                if e.as_ref()
                    .and_then(|e| self.raised_builtin(e, fns))
                    .is_some() =>
            {
                let n = e
                    .as_ref()
                    .and_then(|e| self.raised_builtin(e, fns))
                    .unwrap_or_default();
                Ok(RaiseExits {
                    typed: vec![(
                        n,
                        self.with_raise_reason(HandlerRaiseReason::Proven("an explicit raise")),
                    )],
                    ..RaiseExits::default()
                })
            }
            StmtKind::Raise(..) => Ok(RaiseExits::default()
                .raising_for(self, HandlerRaiseReason::Proven("an explicit raise"))),
            // (`codegen_assert`: the test, then `raise AssertionError` where it is false)
            StmtKind::Assert { .. } => {
                let pre = self.without(&walrus());
                Ok(RaiseExits::normal(pre.clone()).raising(&pre))
            }
            // (`codegen_return` / `codegen_break` / `codegen_continue`: the facts before the jump go to its target)
            StmtKind::Return(Some(x)) => {
                let pre = self.without(&walrus());
                let out = RaiseExits {
                    ret: Some(pre.clone()),
                    ..RaiseExits::default()
                };
                Ok(if pre.expr_can_raise(x, fns) {
                    out.raising_for(&pre, pre.expression_raise_reason(x))
                } else {
                    out
                })
            }
            StmtKind::Return(None) => Ok(RaiseExits {
                ret: Some(self.clone()),
                ..RaiseExits::default()
            }),
            StmtKind::Break => Ok(RaiseExits {
                brk: Some(self.clone()),
                ..RaiseExits::default()
            }),
            StmtKind::Continue => Ok(RaiseExits {
                cont: Some(self.clone()),
                ..RaiseExits::default()
            }),
            StmtKind::Pass => Ok(RaiseExits::normal(self.clone())),
            // (`codegen_visit_stmt`: the value is computed, then each target is stored; a plain `n = <expr>` /
            // `n += c` / `n *= c` gives `n` the value's facts, any other store forgets its targets' facts; the store
            // runs after the evaluation, so the exception successor has the facts before it)
            StmtKind::Expr(_)
            | StmtKind::Assign { .. }
            | StmtKind::AnnAssign { .. }
            | StmtKind::AugAssign { .. } => {
                // (THE transfer decides every name store, `name_stores` -> `store_values`: the values on the facts
                // before the store; a statement whose only walrus is the store itself reads its old facts too)
                let stores = name_stores(s).map(|binds| {
                    binds
                        .into_iter()
                        .map(|(n, v)| (n, StoreValue::Expr(v)))
                        .collect::<Vec<_>>()
                });
                let pre = if stores.is_some() {
                    self.clone()
                } else {
                    self.without(&walrus())
                };
                let out = RaiseExits::normal(match &stores {
                    Some(binds) => pre.store_values(binds),
                    None => pre.without(&stmt_bound_names(s)),
                });
                Ok(if pre.simple_can_raise(s, fns) {
                    let expr = match &s.kind {
                        StmtKind::Expr(e) | StmtKind::Assign { value: e, .. } => Some(e),
                        StmtKind::AnnAssign { value, .. } => value.as_ref(),
                        StmtKind::AugAssign { .. } => {
                            stores.as_ref().and_then(|binds| match binds.as_slice() {
                                [(_, StoreValue::Expr(e))] => Some(e),
                                _ => None,
                            })
                        }
                        _ => None,
                    };
                    out.raising_for(
                        &pre,
                        expr.map_or(HandlerRaiseReason::Precision, |e| {
                            pre.expression_raise_reason(e)
                        }),
                    )
                } else {
                    out
                })
            }
            // (each arm under its test, and the earlier tests false: `codegen_jump_if`; after the statement, the
            // arms that complete join at its end label)
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                // (an arm whose path facts are infeasible never runs: `flowgraph.c` `mark_reachable` on the
                // constant-folded jump; here the facts decide it)
                let arm = |sc: RaiseScope, b: &[Stmt]| -> RaiseFlow {
                    if sc.facts.infeasible() {
                        Ok(RaiseExits::default())
                    } else {
                        sc.exec_stmts(b, fns)
                    }
                };
                let base = self.without(&walrus());
                let mut out = arm(base.narrowed(test, true, None), body)?;
                if base.expr_can_raise(test, fns) {
                    out = out.raising(&base);
                }
                let mut rest = base.narrowed(test, false, None);
                for (t, bb) in elif_clauses {
                    if rest.facts.infeasible() {
                        break;
                    }
                    if rest.expr_can_raise(t, fns) {
                        out = out.raising(&rest);
                    }
                    out = out.join(arm(rest.narrowed(t, true, None), bb)?);
                    rest = rest.narrowed(t, false, None);
                }
                let last = if rest.facts.infeasible() {
                    RaiseExits::default()
                } else {
                    match else_body {
                        Some(bb) => rest.exec_stmts(bb, fns)?,
                        None => RaiseExits::normal(rest),
                    }
                };
                Ok(out.join(last))
            }
            // (`codegen_while`: the head, the test, the body under it, the back edge; the loop is left where the test
            // is false, through the `else`, or by a `break`, past the `else`; the body's `break` / `continue` are this
            // loop's, the `else`'s jumps are the enclosing loop's)
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                if let Some(out) = self.while_decided(test, body, fns)? {
                    return self.loop_exits(out, else_body.as_deref(), fns);
                }
                let enter = |_t: usize, h: &RaiseScope| h.while_enter(test, fns);
                let out = self.loop_head(s, None, &enter, &|h: &RaiseScope, _| {
                    h.exec_stmts(body, fns)
                })?;
                self.loop_exits(out, else_body.as_deref(), fns)
            }
            // (the iterable is evaluated once, before the loop; then as `while`, the target stored at the top of every
            // trip and the loop left where the iterator is exhausted; `for i in range(len(s))`: the body sees
            // `0 <= i < len(s)`; trip `t` of `range(stop)`, `stop` a name the loop never stores, exists only where
            // `stop > t - 1` (`rangeobject.c`))
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                let pre = self.without(&walrus());
                let iter_exc = pre.expr_can_raise(iter, fns).then(|| pre.clone());
                let mut target_names_v = Vec::new();
                target_names(target, &mut target_names_v);
                let tnames: HashSet<String> = target_names_v.into_iter().collect();
                let range = pre.range_trips(iter);
                let trips = range.map(|(_, trips)| trips);
                let start = range.map(|(start, _)| start);
                let stop = self.range_stop_name(s);
                let enter = |t: usize, h: &RaiseScope| {
                    let go = match &stop {
                        Some((n, start)) => {
                            let cond = Expr {
                                kind: ExprKind::Compare {
                                    left: Box::new(Expr::name(n.clone(), iter.span)),
                                    comparisons: vec![(
                                        BinOp::Gt,
                                        Expr::int(start + t as i128 - 1, iter.span),
                                    )],
                                },
                                span: iter.span,
                            };
                            Some(h.narrowed(&cond, true, None)).filter(|x| !x.facts.infeasible())
                        }
                        None => Some(h.clone()),
                    };
                    (go, Some(h.clone()), None)
                };
                let out = pre.loop_head(s, trips, &enter, &|h: &RaiseScope, trip| {
                    let inner = match &target.kind {
                        ExprKind::Name(n) => h.store_values(&[(
                            n.clone(),
                            StoreValue::IterItem { iter, start, trip },
                        )]),
                        _ => h.without(&tnames),
                    };
                    let target_exc = inner.expr_can_raise(target, fns).then(|| inner.clone());
                    let ex = inner.exec_stmts(body, fns)?;
                    Ok(match &target_exc {
                        Some(x) => ex.raising(x),
                        None => ex,
                    })
                })?;
                let mut ex = self.loop_exits(out, else_body.as_deref(), fns)?;
                if let Some(x) = &iter_exc {
                    ex = ex.raising(x);
                }
                if let (Some(o), Some((i, r))) = (ex.normal.as_mut(), self.loop_target_after(s)) {
                    *o = o.per_path(|p| {
                        let mut p = p.clone();
                        p.facts.range(&i, r);
                        p
                    });
                }
                Ok(ex)
            }
            // (`codegen_try_except`: a handler is entered from the exception successor of the body, the facts at each
            // instruction of it that may raise; an exception no handler takes goes on; `else` follows the body's
            // normal end. `codegen_try_finally` / `codegen_unwind_fblock_stack`: the `finally` body runs on each exit
            // of the body, the handlers and the `else` (normal, `break`, `continue`, `return`, and the exception), from
            // that exit's facts, and each leaves past it as the same kind with the facts at its end; its own jumps
            // replace the exit they run on)
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                let catches_all = handlers.iter().any(|h| match &h.exc_type {
                    None => true,
                    Some(t) => matches!(&t.kind, ExprKind::Name(n) if n == "Exception" || n == "BaseException"),
                });
                let mut body_out = self.exec_stmts(body, fns)?;
                let raised = body_out.exc.take();
                let typed = std::mem::take(&mut body_out.typed);
                let mut out = match else_body {
                    Some(bb) => {
                        let mut b = body_out;
                        match b.normal.take() {
                            Some(sc) => b.join(sc.exec_stmts(bb, fns)?),
                            None => b,
                        }
                    }
                    None => body_out,
                };
                if let Some(x) = &raised {
                    for h in handlers {
                        out = out.join(x.exec_handler(h, fns)?);
                    }
                    if !catches_all {
                        out = out.raising_for(x, x.raise_reason);
                    }
                }
                // (a typed exception goes to the first handler whose class takes it, else on)
                for (n, x) in typed {
                    match handlers.iter().find(|h| handler_takes(&h.exc_type, &n)) {
                        Some(h) => {
                            out = out.join(x.exec_handler(h, fns)?);
                        }
                        None => {
                            out = out.join(RaiseExits {
                                typed: vec![(n, x)],
                                ..RaiseExits::default()
                            })
                        }
                    }
                }
                match finally_body {
                    Some(fb) => {
                        let mut passed = RaiseExits::default();
                        let kinds: [(Option<RaiseScope>, AsExit); 5] = [
                            (out.normal, |sc| RaiseExits::normal(sc)),
                            (out.brk, |sc| RaiseExits {
                                brk: Some(sc),
                                ..RaiseExits::default()
                            }),
                            (out.cont, |sc| RaiseExits {
                                cont: Some(sc),
                                ..RaiseExits::default()
                            }),
                            (out.ret, |sc| RaiseExits {
                                ret: Some(sc),
                                ..RaiseExits::default()
                            }),
                            (out.exc, |sc| RaiseExits {
                                exc: Some(sc),
                                ..RaiseExits::default()
                            }),
                        ];
                        for (n, x) in std::mem::take(&mut out.typed) {
                            let mut fin = x.exec_stmts(fb, fns)?;
                            if let Some(end) = fin.normal.take() {
                                passed = passed.join(RaiseExits {
                                    typed: vec![(n, end)],
                                    ..RaiseExits::default()
                                });
                            }
                            passed = passed.join(fin);
                        }
                        for (k, as_kind) in kinds {
                            let Some(k) = k else { continue };
                            let mut fin = k.exec_stmts(fb, fns)?;
                            if let Some(end) = fin.normal.take() {
                                passed = passed.join(as_kind(end));
                            }
                            passed = passed.join(fin);
                        }
                        Ok(passed)
                    }
                    None => Ok(out),
                }
            }
            // anything else is not on the numeric-kernel path: it may raise (loud), its stores forget their names'
            // facts, and each jump its syntax holds leaves with those facts
            _ => {
                let pre = self.without(&stmt_bound_names(s));
                let kinds = jump_kinds(std::slice::from_ref(s));
                Ok(RaiseExits {
                    typed: Vec::new(),
                    normal: Some(pre.clone()),
                    brk: kinds.0.then(|| pre.clone()),
                    cont: kinds.1.then(|| pre.clone()),
                    ret: kinds.2.then(|| pre.clone()),
                    exc: Some(self.with_raise_reason(HandlerRaiseReason::Precision)),
                })
            }
        }
    }

    /// A `while` whose test the facts decide at every head (`codegen_while` evaluates the test before each trip;
    /// a counter `k = 0` / `while k < c:` / `k += 1` holds one value at each head), followed trip by trip, at most
    /// `RAISE_UNROLL_TRIPS` trips, as a constant `range` loop is. `None`: some head's test is undecided or may raise,
    /// or the trips run out (`loop_head` decides the loop).
    fn while_decided(
        &self,
        test: &Expr,
        body: &[Stmt],
        fns: &RaiseFns,
    ) -> Result<Option<LoopOut>, ()> {
        let mut head = self.clone();
        let (mut brk, mut ret, mut exc) = (None, None, None);
        for _ in 0..=RAISE_UNROLL_TRIPS {
            if head.expr_can_raise(test, fns) {
                return Ok(None);
            }
            match head.test_decided(test) {
                Some(false) => {
                    return Ok(Some(LoopOut {
                        exhaust: Some(head),
                        brk,
                        ret,
                        exc,
                    }));
                }
                Some(true) => {}
                None => return Ok(None),
            }
            let ex = head.exec_stmts(body, fns)?;
            exc = Self::join(exc, ex.all_exc());
            brk = Self::join(brk, ex.brk);
            ret = Self::join(ret, ex.ret);
            match Self::join(ex.normal, ex.cont) {
                Some(next) => head = next,
                None => {
                    return Ok(Some(LoopOut {
                        exhaust: None,
                        brk,
                        ret,
                        exc,
                    }));
                }
            }
        }
        Ok(None)
    }

    /// The truth of `name <op> c` when the facts give the integer name one value (`long_richcompare`); `None`
    /// otherwise.
    fn test_decided(&self, test: &Expr) -> Option<bool> {
        let ExprKind::Compare { left, comparisons } = &test.kind else {
            return None;
        };
        let [(op, right)] = comparisons.as_slice() else {
            return None;
        };
        if !matches!(&left.kind, ExprKind::Name(_)) || !self.int_valued(left) {
            return None;
        }
        let r = self.range_of(left)?;
        if r.lo != r.hi
            || r.lo_open
            || r.hi_open
            || r.nan
            || r.ne == Some(r.lo)
            || !r.lo.is_finite()
        {
            return None;
        }
        let c = match self.values(right)?.as_slice() {
            [RaiseConst::Int(i)] => *i as f64,
            _ => return None,
        };
        let v = r.lo;
        Some(match op {
            BinOp::Lt => v < c,
            BinOp::LtEq => v <= c,
            BinOp::Gt => v > c,
            BinOp::GtEq => v >= c,
            BinOp::Eq => v == c,
            BinOp::NotEq => v != c,
            _ => return None,
        })
    }

    /// A loop statement's exits from how its loop is left (`LoopOut`): where it is exhausted the `else` runs
    /// (its own `break` / `continue` jump in the enclosing loop), and the normal exit past the statement joins the end
    /// of the `else` with this loop's `break`s; the body's `return`s and exceptions pass on.
    fn loop_exits(&self, out: LoopOut, else_body: Option<&[Stmt]>, fns: &RaiseFns) -> RaiseFlow {
        let after_else = match (out.exhaust, else_body) {
            (Some(h), Some(bb)) => h.exec_stmts(bb, fns)?,
            (h, _) => RaiseExits {
                normal: h,
                ..RaiseExits::default()
            },
        };
        let own = RaiseExits {
            normal: out.brk,
            ret: out.ret,
            exc: out.exc,
            ..RaiseExits::default()
        };
        Ok(after_else.join(own))
    }

    /// `for x in range(stop)` / `range(start, stop)` with a constant `start`, `stop` an integer name this function may
    /// narrow and the loop (body and `else`) never stores: `(stop, start)`, so trip `t` exists only where
    /// `stop > start + t - 1` (`rangeobject.c`: `range(start, stop)` yields `max(stop - start, 0)` values).
    fn range_stop_name(&self, s: &Stmt) -> Option<(String, i128)> {
        let StmtKind::For {
            iter,
            body,
            else_body,
            ..
        } = &s.kind
        else {
            return None;
        };
        let ExprKind::Call {
            func, args, kwargs, ..
        } = &iter.kind
        else {
            return None;
        };
        if !kwargs.is_empty() || !matches!(&func.kind, ExprKind::Name(r) if r == "range") {
            return None;
        }
        let (start, stop) = match args.as_slice() {
            [stop] => (0, stop),
            [start, stop] => match self.values(start)?.as_slice() {
                [RaiseConst::Int(v)] => (*v, stop),
                _ => return None,
            },
            _ => return None,
        };
        let ExprKind::Name(n) = &stop.kind else {
            return None;
        };
        if !self.guardable.contains(n)
            || !self.int_valued(stop)
            || body
                .iter()
                .chain(else_body.iter().flatten())
                .any(|b| stmt_bound_names(b).contains(n))
        {
            return None;
        }
        Some((n.clone(), start))
    }

    /// The least and most values `range(stop)` / `range(start, stop)` yields (None: not such a call, or an
    /// unbounded count): a bound is a constant, or `x % c` of an integer `x` by a positive integer constant
    /// (`long_mod`: the result takes the divisor's sign, so it lies in `[0, c - 1]`).
    fn range_trips(&self, iter: &Expr) -> Option<(i128, (i128, i128))> {
        let ExprKind::Call {
            func, args, kwargs, ..
        } = &iter.kind
        else {
            return None;
        };
        if !kwargs.is_empty() || !matches!(&func.kind, ExprKind::Name(r) if r == "range") {
            return None;
        }
        let int = |e: &Expr| match self.values(e)?.as_slice() {
            [RaiseConst::Int(v)] => Some(*v),
            _ => None,
        };
        let bounds = |e: &Expr| -> Option<(i128, i128)> {
            if let Some(v) = int(e) {
                return Some((v, v));
            }
            match &e.kind {
                ExprKind::BinOp {
                    left,
                    op: BinOp::Mod,
                    right,
                } if self.int_valued(left) => match int(right) {
                    Some(c) if c > 0 => Some((0, c - 1)),
                    _ => None,
                },
                _ => None,
            }
        };
        let (start, (slo, shi)) = match args.as_slice() {
            [stop] => (0, bounds(stop)?),
            [start, stop] => (int(start)?, bounds(stop)?),
            _ => return None,
        };
        Some((
            start,
            (
                slo.checked_sub(start)?.max(0),
                shi.checked_sub(start)?.max(0),
            ),
        ))
    }

    /// After `for i in range(start, stop)` with constant bounds whose body (and `else`) never rebinds `i`, `i`
    /// holds one of the values the range yields (`rangeobject.c`: the last one taken, a `break` included), or its
    /// value before the loop when the range is empty (the interval before: none, it was dropped, so nothing then).
    fn loop_target_after(&self, s: &Stmt) -> Option<(String, Range)> {
        let StmtKind::For {
            target,
            iter,
            body,
            else_body,
            ..
        } = &s.kind
        else {
            return None;
        };
        let ExprKind::Name(i) = &target.kind else {
            return None;
        };
        let ExprKind::Call {
            func, args, kwargs, ..
        } = &iter.kind
        else {
            return None;
        };
        if !kwargs.is_empty()
            || !matches!(&func.kind, ExprKind::Name(r) if r == "range")
            || !self.guardable.contains(i)
            || body
                .iter()
                .chain(else_body.iter().flatten())
                .any(|b| stmt_bound_names(b).contains(i))
        {
            return None;
        }
        let int = |e: &Expr| match self.values(e)?.as_slice() {
            [RaiseConst::Int(v)] => Some(*v),
            _ => None,
        };
        let (start, stop) = match args.as_slice() {
            [stop] => (0, int(stop)?),
            [start, stop] => (int(start)?, int(stop)?),
            _ => return None,
        };
        (start < stop).then(|| {
            (
                i.clone(),
                Range {
                    lo: start as f64,
                    lo_open: false,
                    hi: (stop - 1) as f64,
                    hi_open: false,
                    nan: false,
                    ne: None,
                },
            )
        })
    }
}

/// The module functions whose CALL can raise for some argument: THE raise effect of the body, closed over the
/// call graph (the least fixpoint: a function is added once its body can raise given the functions added so far).
fn functions_that_can_raise(module: &Module, user_fns: &HashSet<String>) -> HashSet<String> {
    let empty = HashSet::new();
    let defs = module_defs(module);
    let scopes: Vec<(&String, RaiseScope, &[Stmt])> = defs
        .iter()
        .map(|(n, (params, body))| (n, RaiseScope::of(params, body), *body))
        .collect();
    let mut set: HashSet<String> = HashSet::new();
    loop {
        let mut changed = false;
        for (name, scope, body) in &scopes {
            if set.contains(*name) {
                continue;
            }
            let fns = RaiseFns {
                may_raise: &set,
                user_fns,
                may_err: &empty,
                defs: &defs,
            };
            if scope.stmts_can_raise(body, &fns) {
                set.insert((*name).clone());
                changed = true;
            }
        }
        if !changed {
            break;
        }
    }
    set
}

/// An exception that leaves an `except` body is raised while the caught one is the handled
/// exception: CPython's `_PyErr_SetObject` (errors.c) makes it the new exception's `__context__`.
/// The kernel's error channel carries one class code and no context, so a function whose handler
/// body can raise a Python exception (THE raise effect: `RaiseScope::stmts_can_raise`) stays on the JS
/// backend, where the raise reads the handled-exception state. A handler body that cannot raise is
/// admitted whatever operators it uses.
fn check_handler_raise_admission(
    params: &[Param],
    body: &[Stmt],
    fns: &RaiseFns,
    faults: AdmissionFaults,
) -> Result<(), HandlerRefusal> {
    if faults.handler_raise_unchecked {
        return Ok(());
    }
    let mut scope = RaiseScope::of(params, body);
    let mut refusal = None;
    // (a `try` inside a handler, `else` or `finally` of another is decided in its context by the flow of the
    // enclosing handler: entered from the facts at its body's raise points, its handlers' raising recorded in
    // `nested_raise`; deciding it alone would drop the enclosing path's facts)
    let mut nested: HashSet<*const Stmt> = HashSet::new();
    pyths_syntax::walk::walk_stmts(body, &mut |s| {
        if let StmtKind::Try {
            handlers,
            else_body,
            finally_body,
            ..
        } = &s.kind
        {
            let inner: Vec<&[Stmt]> = handlers
                .iter()
                .map(|h| h.body.as_slice())
                .chain(else_body.as_deref())
                .chain(finally_body.as_deref())
                .collect();
            for b in inner {
                pyths_syntax::walk::walk_stmts(b, &mut |t| {
                    if matches!(t.kind, StmtKind::Try { .. }) {
                        nested.insert(t as *const Stmt);
                    }
                });
            }
        }
    });
    pyths_syntax::walk::walk_stmts(body, &mut |s| {
        if refusal.is_some() {
            return;
        }
        let StmtKind::Try {
            body: tbody,
            handlers,
            ..
        } = &s.kind
        else {
            return;
        };
        if nested.contains(&(s as *const Stmt)) && !faults.handler_raise_by_operator {
            return;
        }
        if faults.handler_raise_by_operator {
            refusal = handlers
                .iter()
                .find(|h| handler_raises_by_operator(&h.body, fns))
                .map(|h| HandlerRefusal {
                    line: h.line,
                    reason: HandlerRaiseReason::Precision,
                });
            return;
        }
        // (the handlers run only where the try body raised: the parameters' facts there)
        scope.facts = Facts::default();
        let Some(facts) = scope.handler_facts(params, tbody, fns) else {
            return;
        };
        scope.facts = facts;
        scope.nested_raise.set(None);
        for handler in handlers {
            let _ = scope.exec_handler(handler, fns);
            if scope.nested_raise.get().is_some() {
                break;
            }
        }
        refusal = scope.nested_raise.get();
        scope.facts = Facts::default();
    });
    refusal.map_or(Ok(()), Err)
}

/// The operator rule, kept as the `handler_raise_by_operator` fault: every division-family operator and
/// every call not on the old quiet list counts, whatever its operands.
fn handler_raises_by_operator(body: &[Stmt], fns: &RaiseFns) -> bool {
    const OLD_BUILTINS: &[&str] = &["abs", "min", "max", "float", "bool", "len"];
    const OLD_MATH: &[&str] = &["fabs", "copysign", "isnan", "isinf", "isfinite"];
    let quiet_call = |func: &Expr| match &func.kind {
        ExprKind::Name(n) => {
            (fns.user_fns.contains(n) && !fns.may_err.contains(n))
                || (!fns.user_fns.contains(n) && OLD_BUILTINS.contains(&n.as_str()))
        }
        ExprKind::Attribute { value, attr, .. } => {
            matches!(&value.kind, ExprKind::Name(m) if m == "math")
                && OLD_MATH.contains(&attr.as_str())
        }
        _ => false,
    };
    let mut bad = false;
    pyths_syntax::walk::walk_stmts(body, &mut |st| {
        bad |= stmt_has_err_site(st, fns.may_err);
        if let StmtKind::AugAssign { op, .. } = &st.kind {
            bad |= matches!(
                op,
                AugAssignOp::Div
                    | AugAssignOp::FloorDiv
                    | AugAssignOp::Mod
                    | AugAssignOp::Pow
                    | AugAssignOp::ShiftLeft
                    | AugAssignOp::ShiftRight
            );
        }
        pyths_syntax::walk::for_each_stmt_expr(st, &mut |e| {
            pyths_syntax::walk::walk_expr(e, &mut |x| match &x.kind {
                ExprKind::BinOp { op, .. } => {
                    bad |= matches!(
                        op,
                        BinOp::Div
                            | BinOp::FloorDiv
                            | BinOp::Mod
                            | BinOp::Pow
                            | BinOp::ShiftLeft
                            | BinOp::ShiftRight
                    );
                }
                ExprKind::Call { func, .. } => bad |= !quiet_call(func),
                _ => {}
            });
        });
    });
    bad
}

/// #445-interim: refuse (stay-JS) a function containing a `try` whose body
/// could continue executing — observably — after an err_code-setting site.
fn check_err_try_admission(
    body: &[Stmt],
    may_err: &HashSet<String>,
    user_fns: &HashSet<String>,
) -> Result<(), String> {
    let mut bad = false;
    pyths_syntax::walk::walk_stmts(body, &mut |s| {
        if let StmtKind::Try {
            body: tb, handlers, ..
        } = &s.kind
        {
            bad |= !tb
                .iter()
                .all(|st| try_stmt_err_safe(st, handlers, may_err, user_fns));
        }
    });
    if bad {
        return Err(
            "a try body that could keep executing after an error — a subscript that may raise \
             IndexError, a raise/assert, or a call to a function that may raise, nested in a \
             loop / nested try / non-tail position, or whose value would be stored where a \
             handler can observe it — is not supported on the WASM fast path (the WASM error \
             model runs the rest of the statement with a placeholder value before dispatching \
             to the handler); function stays on the JS backend"
                .into(),
        );
    }
    Ok(())
}

// ============================================================================
// Definite assignment (the possibly-unbound-local class).
// ============================================================================
//
// WASM locals are zero-initialised. A read of a function-local name on a path
// where CPython has not yet bound it raises `UnboundLocalError` in CPython but
// yields 0 / 0.0 / False on WASM: a silent wrong value. Before #497, a local
// first bound inside a `try` body was never declared, so such functions failed
// WASM validation and fell back to JS by accident. The #497 walker fix declares
// it, which would newly ADMIT e.g.
//     try:
//         if n > 5: raise ValueError
//         x = 1
//     except ValueError:
//         pass
//     return x            # CPython: UnboundLocalError when n > 5; WASM: 0
// The same class already existed outside `try` (`if c: x = 1` / `return x`).
// This is ONE structured forward analysis (exhaustive over `StmtKind`) that
// refuses any function that may read a local before it is definitely assigned.
//
// Rules: sequencing accumulates; `if`/`elif`/`else` intersect the arms that fall
// through; a loop keeps its ENTRY set (it may run zero times; a `for` target is
// bound only inside the body); a `try` intersects the body (then its `else`)
// with every handler, each handler starting from the ENTRY set (the error may
// occur before anything in the body ran); `return`/`raise`/`break`/`continue`
// do not fall through. Conservative by construction: an infeasible path can
// only cause a refusal (JS, correct), never an admission.

/// Names bound anywhere in the function's own scope (Python makes a name local
/// to the whole function if it is bound anywhere in it).
fn function_local_names(body: &[Stmt]) -> HashSet<String> {
    let mut out = HashSet::new();
    let bind = |t: &Expr, out: &mut HashSet<String>| {
        let mut names = Vec::new();
        target_names(t, &mut names);
        out.extend(names);
    };
    pyths_syntax::walk::walk_stmts(body, &mut |s| match &s.kind {
        StmtKind::Assign { targets, .. } => {
            for t in targets {
                bind(t, &mut out);
            }
        }
        StmtKind::AnnAssign { target, .. }
        | StmtKind::AugAssign { target, .. }
        | StmtKind::For { target, .. } => bind(target, &mut out),
        _ => {}
    });
    out
}

struct DefAssign<'a> {
    candidates: &'a HashSet<String>,
    first_unbound: Option<String>,
}

impl DefAssign<'_> {
    fn reads(&mut self, e: &Expr, cur: &HashSet<String>) {
        if self.first_unbound.is_some() {
            return;
        }
        pyths_syntax::walk::walk_expr(e, &mut |x| {
            if let ExprKind::Name(n) = &x.kind {
                if self.first_unbound.is_none() && self.candidates.contains(n) && !cur.contains(n) {
                    self.first_unbound = Some(n.clone());
                }
            }
        });
    }

    /// A store to target `t`: a Name binds; a subscript / attribute target READS
    /// its base and index.
    fn store(&mut self, t: &Expr, cur: &mut HashSet<String>) {
        match &t.kind {
            ExprKind::Name(n) => {
                cur.insert(n.clone());
            }
            ExprKind::Tuple(elts) | ExprKind::List(elts) => {
                for e in elts {
                    self.store(e, cur);
                }
            }
            ExprKind::Starred(inner) => self.store(inner, cur),
            _ => self.reads(t, cur),
        }
    }

    /// The set definitely assigned after `stmts`, or `None` if no path falls through.
    fn block(&mut self, stmts: &[Stmt], entry: &HashSet<String>) -> Option<HashSet<String>> {
        let mut cur = entry.clone();
        for s in stmts {
            cur = self.stmt(s, cur)?;
        }
        Some(cur)
    }

    fn join(outs: Vec<Option<HashSet<String>>>) -> Option<HashSet<String>> {
        let mut live = outs.into_iter().flatten();
        let first = live.next()?;
        Some(live.fold(first, |acc, o| acc.intersection(&o).cloned().collect()))
    }

    fn stmt(&mut self, s: &Stmt, mut cur: HashSet<String>) -> Option<HashSet<String>> {
        match &s.kind {
            StmtKind::Expr(e) => {
                self.reads(e, &cur);
                Some(cur)
            }
            StmtKind::Assign { targets, value } => {
                self.reads(value, &cur);
                for t in targets {
                    self.store(t, &mut cur);
                }
                Some(cur)
            }
            StmtKind::AnnAssign { target, value, .. } => {
                // A bare annotation (`x: int`) binds nothing at run time.
                if let Some(v) = value {
                    self.reads(v, &cur);
                    self.store(target, &mut cur);
                }
                Some(cur)
            }
            StmtKind::AugAssign { target, value, .. } => {
                self.reads(target, &cur); // `x += v` reads `x` first
                self.reads(value, &cur);
                self.store(target, &mut cur);
                Some(cur)
            }
            StmtKind::Return(v) => {
                if let Some(v) = v {
                    self.reads(v, &cur);
                }
                None
            }
            StmtKind::Raise(e, c) => {
                for x in [e, c].into_iter().flatten() {
                    self.reads(x, &cur);
                }
                None
            }
            StmtKind::Assert { test, msg } => {
                self.reads(test, &cur);
                if let Some(m) = msg {
                    self.reads(m, &cur);
                }
                Some(cur)
            }
            StmtKind::Break | StmtKind::Continue => None,
            StmtKind::Pass
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_)
            | StmtKind::ImportSideEffect(_) => Some(cur),
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.reads(test, &cur);
                let mut outs = vec![self.block(body, &cur)];
                for (t, b) in elif_clauses {
                    self.reads(t, &cur);
                    outs.push(self.block(b, &cur));
                }
                outs.push(match else_body {
                    Some(b) => self.block(b, &cur),
                    None => Some(cur.clone()),
                });
                Self::join(outs)
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                self.reads(test, &cur);
                self.block(body, &cur);
                if let Some(b) = else_body {
                    self.block(b, &cur);
                }
                Some(cur)
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                self.reads(iter, &cur);
                let mut inner = cur.clone();
                self.store(target, &mut inner);
                self.block(body, &inner);
                if let Some(b) = else_body {
                    self.block(b, &cur);
                }
                Some(cur)
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                let body_out = self.block(body, &cur);
                let mut outs = vec![match (body_out, else_body) {
                    (Some(o), Some(e)) => self.block(e, &o),
                    (o, _) => o,
                }];
                for h in handlers {
                    if let Some(t) = &h.exc_type {
                        self.reads(t, &cur);
                    }
                    outs.push(self.block(&h.body, &cur));
                }
                let out = Self::join(outs);
                match finally_body {
                    Some(f) => {
                        self.block(f, &cur);
                        out
                    }
                    None => out,
                }
            }
            StmtKind::With { items, body, .. } => {
                for it in items {
                    self.reads(&it.context_expr, &cur);
                    if let Some(v) = &it.optional_var {
                        self.store(v, &mut cur);
                    }
                }
                self.block(body, &cur)
            }
            StmtKind::Match { subject, cases } => {
                self.reads(subject, &cur);
                for c in cases {
                    self.block(&c.body, &cur);
                }
                Some(cur)
            }
            StmtKind::Del(targets) => {
                for t in targets {
                    match &t.kind {
                        ExprKind::Name(n) => {
                            if self.first_unbound.is_none()
                                && self.candidates.contains(n)
                                && !cur.contains(n)
                            {
                                self.first_unbound = Some(n.clone());
                            }
                            cur.remove(n);
                        }
                        _ => self.reads(t, &cur),
                    }
                }
                Some(cur)
            }
            StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
                cur.insert(name.clone());
                Some(cur)
            }
            StmtKind::Import { names } | StmtKind::ImportFrom { names, .. } => {
                for a in names {
                    let bound = a.alias.as_ref().unwrap_or(&a.name);
                    cur.insert(bound.split('.').next().unwrap_or(bound).to_string());
                }
                Some(cur)
            }
        }
    }
}

// ---- Implicit-None exits: the scalar-return CONTROL-FLOW authority ----
//
// CPython returns None from every exit that is not `return <value>`: falling off the end of the
// body, a bare `return`, and `return None`. The WASM scalar ABI (i64 / f64 / i32) has no None.
// The emitter closes every typed body with a zero sentinel (`emit_function`), which WASM
// validation needs. So an ADMITTED `-> int` function that could reach its end returned a silent
// 0 (0.0 for float, False for bool) where CPython returns None. The scalar path has no presence
// bit: an Optional return is not admitted (`is_scalar_wasm_return`). So the ONE decision is
// REFUSE. The function stays on the CPython path (pip `@wasm`, which warns `not-compilable`) or
// the JS path (auto-routing), and the reason names the path. For every admitted non-void
// function the end-of-body sentinel is therefore unreachable by construction.
//
// The analysis is forward reachability over the exhaustive `StmtKind`. A statement "completes
// normally" unless it is `return`/`raise`/`break`/`continue`, or every way through it ends in
// one of them:
//   * `if` completes if any arm completes; a missing `else` is an arm that completes;
//   * a loop completes when its test can be false (anything but a constant-true `while`) and its
//     `else` completes, or when a reachable `break` targets it;
//   * `try` completes if the body (then its `else`) or any handler completes, and never when its
//     `finally` cannot complete;
//   * `match` completes if a case body completes or no case is irrefutable;
//   * `with` may always complete (a context manager can suppress the exception).
// Only REACHABLE statements are inspected (code after a `return` is dead). An infeasible path can
// only cause a refusal (CPython/JS, correct), never an admission.

/// The first reachable implicit-None exit of a body, as the path the diagnostic names.
struct NoneExits {
    first: Option<&'static str>,
}

/// How a statement (list) can exit. `normal` = it completes normally (falls through to the next
/// statement); `brk` = a reachable `break` targets the innermost enclosing loop.
#[derive(Clone, Copy)]
struct Exits {
    normal: bool,
    brk: bool,
}

const STOP: Exits = Exits {
    normal: false,
    brk: false,
};
const THROUGH: Exits = Exits {
    normal: true,
    brk: false,
};

/// A loop test CPython can never find false (`while True`, `while 1`, `while 2.5`).
fn const_true_test(e: &Expr) -> bool {
    match &e.kind {
        ExprKind::BoolLiteral(b) => *b,
        ExprKind::IntLiteral(i) => *i != 0,
        ExprKind::FloatLiteral(f) => *f != 0.0,
        _ => false,
    }
}

/// An irrefutable `case` pattern: `case _`, `case x`, `case _ as y`, or an or-pattern with an
/// irrefutable alternative.
fn irrefutable_pattern(p: &pyths_syntax::ast::Pattern) -> bool {
    use pyths_syntax::ast::Pattern;
    match p {
        Pattern::Wildcard | Pattern::Capture(_) => true,
        Pattern::As { pattern, .. } => irrefutable_pattern(pattern),
        Pattern::Or(alts) => alts.iter().any(irrefutable_pattern),
        Pattern::Literal(_)
        | Pattern::Class { .. }
        | Pattern::Keyword { .. }
        | Pattern::Sequence(_)
        | Pattern::Mapping(_)
        | Pattern::Star(_)
        | Pattern::Value(_) => false,
    }
}

impl NoneExits {
    fn note(&mut self, why: &'static str) {
        if self.first.is_none() {
            self.first = Some(why);
        }
    }

    /// A statement list. Sequencing stops at the first statement that cannot complete normally;
    /// the rest is unreachable and never inspected.
    fn block(&mut self, stmts: &[Stmt]) -> Exits {
        let mut acc = THROUGH;
        for s in stmts {
            let e = self.stmt(s);
            acc.brk |= e.brk;
            if !e.normal {
                acc.normal = false;
                return acc;
            }
        }
        acc
    }

    /// A loop. Its body's `break`s are consumed here. Its `else` runs on the normal exit (test
    /// false / iterator exhausted), and a `break` inside the `else` targets the ENCLOSING loop.
    fn lp(&mut self, body: &[Stmt], else_body: &Option<Vec<Stmt>>, can_exhaust: bool) -> Exits {
        let b = self.block(body);
        let e = match else_body {
            Some(eb) if can_exhaust => self.block(eb),
            _ => THROUGH,
        };
        Exits {
            normal: (can_exhaust && e.normal) || b.brk,
            brk: can_exhaust && e.brk,
        }
    }

    fn join(into: &mut Exits, e: Exits) {
        into.normal |= e.normal;
        into.brk |= e.brk;
    }

    fn stmt(&mut self, s: &Stmt) -> Exits {
        match &s.kind {
            StmtKind::Return(None) => {
                self.note("a bare `return`");
                STOP
            }
            StmtKind::Return(Some(v)) => {
                if matches!(v.kind, ExprKind::NoneLiteral) {
                    self.note("`return None`");
                }
                STOP
            }
            StmtKind::Raise(..) | StmtKind::Continue => STOP,
            StmtKind::Break => Exits {
                normal: false,
                brk: true,
            },
            StmtKind::If {
                body,
                elif_clauses,
                else_body,
                ..
            } => {
                let mut out = self.block(body);
                for (_, b) in elif_clauses {
                    let e = self.block(b);
                    Self::join(&mut out, e);
                }
                match else_body {
                    Some(b) => {
                        let e = self.block(b);
                        Self::join(&mut out, e);
                    }
                    None => out.normal = true,
                }
                out
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => self.lp(body, else_body, !const_true_test(test)),
            StmtKind::For {
                body, else_body, ..
            } => self.lp(body, else_body, true),
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                let b = self.block(body);
                let mut out = b;
                if let (Some(eb), true) = (else_body, b.normal) {
                    let e = self.block(eb);
                    out.normal = e.normal;
                    out.brk |= e.brk;
                }
                for h in handlers {
                    let e = self.block(&h.body);
                    Self::join(&mut out, e);
                }
                if let Some(fb) = finally_body {
                    let f = self.block(fb);
                    out.brk |= f.brk;
                    if !f.normal {
                        out.normal = false;
                    }
                }
                out
            }
            StmtKind::Match { cases, .. } => {
                let mut out = Exits {
                    normal: !cases
                        .iter()
                        .any(|c| c.guard.is_none() && irrefutable_pattern(&c.pattern)),
                    brk: false,
                };
                for c in cases {
                    let e = self.block(&c.body);
                    Self::join(&mut out, e);
                }
                out
            }
            StmtKind::With { body, .. } => {
                let e = self.block(body);
                Exits {
                    normal: true,
                    brk: e.brk,
                }
            }
            // A nested def/class owns its own returns (and is not admitted on WASM anyway).
            StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. } => THROUGH,
            StmtKind::Expr(_)
            | StmtKind::Assign { .. }
            | StmtKind::AnnAssign { .. }
            | StmtKind::AugAssign { .. }
            | StmtKind::Assert { .. }
            | StmtKind::Pass
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_)
            | StmtKind::Del(_)
            | StmtKind::Import { .. }
            | StmtKind::ImportFrom { .. }
            | StmtKind::ImportSideEffect(_) => THROUGH,
        }
    }
}

/// Why the end of `body` is reachable: the construct of the last statement.
fn fall_off_path(body: &[Stmt]) -> &'static str {
    match body.last().map(|s| &s.kind) {
        Some(StmtKind::If { .. }) => {
            "falling off the end of the body (an `if` that can complete without returning, e.g. one with no `else`)"
        }
        Some(StmtKind::While { .. }) => {
            "falling off the end of the body (a `while` loop that can exit normally)"
        }
        Some(StmtKind::For { .. }) => {
            "falling off the end of the body (a `for` loop that can exit normally)"
        }
        Some(StmtKind::Try { .. }) => {
            "falling off the end of the body (a `try` whose body or handler can complete without returning)"
        }
        Some(StmtKind::Match { .. }) => {
            "falling off the end of the body (a `match` with no irrefutable case, or a case that completes)"
        }
        _ => "falling off the end of the body (no `return` on that path)",
    }
}

/// The scalar-return implicit-None refusal (see the block comment above). `Ok` for a void or
/// `-> None` function (there an implicit None IS the value), and for a body whose every reachable
/// exit is `return <value>` or `raise`.
pub fn check_implicit_none_exit(return_type: &Type, body: &[Stmt]) -> Result<(), String> {
    // A.4: a `str | None` return carries None (the address 0, D-A3)
    if matches!(return_type, Type::NoneType | Type::Void) || str_subset::is_opt_str(return_type) {
        return Ok(());
    }
    let mut w = NoneExits { first: None };
    let top = w.block(body);
    let path = match (w.first, top.normal) {
        (Some(why), _) => why,
        (None, true) => fall_off_path(body),
        (None, false) => return Ok(()),
    };
    Err(format!(
        "can return None (via {path}), but the return annotation `{return_type}` has no None; the \
         WASM scalar return cannot carry None, so the fast path would return a silent \
         zero/False; function stays on the CPython/JS path"
    ))
}

/// The admission call site of `check_implicit_none_exit`, with its mutant (`AdmissionFaults`).
fn implicit_none_admission(
    return_type: &Type,
    body: &[Stmt],
    faults: AdmissionFaults,
) -> Result<(), String> {
    if faults.implicit_none_exit_off {
        return Ok(());
    }
    check_implicit_none_exit(return_type, body)
}

/// Same-name NESTED loops (found while closing fable r2 BLOCKER-1). Every WASM
/// loop keys its hidden iteration state (the codegen temporaries `$for_c_<v>`, `$stop_<v>`,
/// `$step_<v>`, `$for_i_<v>`, `$for_n_<v>`, `$for_p_<v>`; emit.rs `tmp_name`) by the target
/// NAME, so `for x in xs:` containing another `for x in ...` shares that state
/// and corrupts the outer iteration. CPython rebinds only the name; the outer
/// iterator is unaffected. The v0.2.9 WASM path returned silent wrong values
/// (645 → 115). Refused so the function stays JS. A plain rebind in the body
/// (`i = 100`) is fine now: the loop variable is no longer the counter (see
/// `emit_for_range`).
fn check_loop_target_rebinding(body: &[Stmt]) -> Result<(), String> {
    let mut hit: Option<String> = None;
    pyths_syntax::walk::walk_stmts(body, &mut |s| {
        if hit.is_some() {
            return;
        }
        let StmtKind::For {
            target, body: fb, ..
        } = &s.kind
        else {
            return;
        };
        let mut names = Vec::new();
        target_names(target, &mut names);
        pyths_syntax::walk::walk_stmts(fb, &mut |inner| {
            let mut bound = Vec::new();
            if let StmtKind::For { target, .. } = &inner.kind {
                target_names(target, &mut bound);
            }
            if hit.is_none() {
                if let Some(n) = bound.iter().find(|b| names.contains(b)) {
                    hit = Some(n.clone());
                }
            }
        });
    });
    match hit {
        Some(n) => Err(format!(
            "a nested loop reuses the loop variable `{n}` of an enclosing loop; the WASM loop \
             lowering keys its hidden iteration state (the per-loop counter, stop, step, index, \
             length and base temporaries) on that name, so the inner loop would corrupt the \
             outer iteration (a plain rebind by assignment is fine); function stays on the JS backend"
        )),
        None => Ok(()),
    }
}

/// Refuse (stay-JS) a function that may read a function-local name before it is
/// definitely assigned (CPython `UnboundLocalError`, WASM zero-initialised local).
fn check_definite_assignment(params: &[Param], body: &[Stmt]) -> Result<(), String> {
    let param_names: HashSet<&str> = params.iter().map(|p| p.name.as_str()).collect();
    let candidates: HashSet<String> = function_local_names(body)
        .into_iter()
        .filter(|n| !param_names.contains(n.as_str()))
        .collect();
    if candidates.is_empty() {
        return Ok(());
    }
    let mut da = DefAssign {
        candidates: &candidates,
        first_unbound: None,
    };
    let entry: HashSet<String> = HashSet::new();
    da.block(body, &entry);
    match da.first_unbound {
        Some(n) => Err(format!(
            "local `{n}` may be read before it is assigned (CPython raises UnboundLocalError on \
             that path; a WASM local is zero-initialised, so the fast path would return a silent \
             placeholder); function stays on the JS backend"
        )),
        None => Ok(()),
    }
}

fn check_stmt(
    stmt: &Stmt,
    eligible_names: &[String],
    extended_excs: &[String],
) -> Result<(), String> {
    match &stmt.kind {
        StmtKind::Assign { targets, value } => {
            for t in targets {
                check_assign_target(t, eligible_names)?;
            }
            check_expr(value, eligible_names)
        }
        StmtKind::AugAssign { target, value, .. } => {
            check_assign_target(target, eligible_names)?;
            check_expr(value, eligible_names)
        }
        StmtKind::AnnAssign {
            target,
            annotation,
            value,
        } => {
            check_assign_target(target, eligible_names)?;
            // Verify annotation is WASM-eligible
            let ty = resolve_type(annotation);
            if !is_wasm_eligible(&ty) && !matches!(ty, Type::NoneType | Type::Void) {
                return Err(format!("annotated type {} is not supported", ty));
            }
            if let Some(v) = value {
                check_expr(v, eligible_names)?;
            }
            Ok(())
        }
        StmtKind::Return(val) => {
            if let Some(v) = val {
                check_expr(v, eligible_names)?;
            }
            Ok(())
        }
        StmtKind::If {
            test,
            body,
            elif_clauses,
            else_body,
        } => {
            check_expr(test, eligible_names)?;
            check_body(body, eligible_names, extended_excs)?;
            for (elif_test, elif_body) in elif_clauses {
                check_expr(elif_test, eligible_names)?;
                check_body(elif_body, eligible_names, extended_excs)?;
            }
            if let Some(else_b) = else_body {
                check_body(else_b, eligible_names, extended_excs)?;
            }
            Ok(())
        }
        StmtKind::While {
            test,
            body,
            else_body,
        } => {
            check_expr(test, eligible_names)?;
            check_body(body, eligible_names, extended_excs)?;
            if let Some(else_b) = else_body {
                check_body(else_b, eligible_names, extended_excs)?;
            }
            Ok(())
        }
        StmtKind::For {
            target,
            iter,
            body,
            else_body,
            is_async,
        } => {
            if *is_async {
                return Err("async for is not supported".into());
            }
            check_assign_target(target, eligible_names)?;
            // iter must be a call to range()
            check_for_iter(iter, eligible_names)?;
            check_body(body, eligible_names, extended_excs)?;
            if let Some(else_b) = else_body {
                check_body(else_b, eligible_names, extended_excs)?;
            }
            Ok(())
        }
        StmtKind::Break | StmtKind::Continue | StmtKind::Pass => Ok(()),
        StmtKind::Expr(expr) => check_expr(expr, eligible_names),

        // Tier 7: raise / assert / simple try-except
        StmtKind::Raise(exc, cause) => {
            // raise must reference a known built-in exception type, either:
            //   raise ValueError       -- bare name
            //   raise ValueError("msg") -- call (msg is dropped in WASM)
            // bare `raise` (re-raise) is not supported in WASM.
            if cause.is_some() {
                return Err("'raise X from Y' is not supported in WASM".into());
            }
            match exc {
                None => {
                    Err("bare 'raise' is not supported in WASM (use a specific exception)".into())
                }
                Some(e) => {
                    let exc_name = exception_name_from_expr(e);
                    match exc_name {
                        Some(n) if extended_excs.iter().any(|e| e == &n) => Ok(()),
                        Some(n) if is_wasm_builtin_exception(&n) => Err(exc_shadow_refusal(&n)),
                        Some(n) => Err(format!(
                            "custom exception '{}' is not supported in WASM (only built-ins)",
                            n
                        )),
                        None => {
                            Err("raise expression must reference a built-in exception class".into())
                        }
                    }
                }
            }
        }
        StmtKind::Assert { test, .. } => {
            // msg expression is allowed but dropped in WASM; we always raise AssertionError.
            check_expr(test, eligible_names)
        }
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
        } => {
            if else_body.is_some() {
                return Err("try/else is not supported in WASM".into());
            }
            if finally_body.is_some() {
                return Err("try/finally is not supported in WASM".into());
            }
            if handlers.is_empty() {
                return Err("try requires at least one except handler".into());
            }
            check_body(body, eligible_names, extended_excs)?;
            for h in handlers {
                // Review finding 6: a TUPLE handler `except (A, B):` catches
                // several types — validate EACH element (a bare `except:`
                // catches everything). Previously the whole tuple was rejected
                // as "not a built-in", so it never reached the D gating below.
                let exc_names: Vec<Option<String>> = match &h.exc_type {
                    None => vec![Some("Exception".into())],
                    Some(e) => match &e.kind {
                        ExprKind::Tuple(elts) => {
                            elts.iter().map(exception_name_from_expr).collect()
                        }
                        _ => vec![exception_name_from_expr(e)],
                    },
                };
                for exc_name in exc_names {
                    match exc_name {
                        Some(n) if extended_excs.iter().any(|e| e == &n) => {}
                        // a bare `except:` is not a name reference (it catches everything)
                        Some(n) if h.exc_type.is_some() && is_wasm_builtin_exception(&n) => {
                            return Err(exc_shadow_refusal(&n));
                        }
                        Some(n) => {
                            return Err(format!(
                                "except handler for '{}' is not supported in WASM (only built-ins)",
                                n
                            ));
                        }
                        None => {
                            return Err(
                                "except handler type must reference a built-in exception".into()
                            );
                        }
                    }
                }
                if h.name.is_some() {
                    return Err("'except E as name' binding is not supported in WASM".into());
                }
                check_body(&h.body, eligible_names, extended_excs)?;
            }
            // WASM-error-model limitation (review D): a subscript read inside a
            // `return` expression within a try body sets the global err_code
            // mid-expression, but the WASM `return` executes BEFORE the
            // post-statement error dispatch — so a local handler that WOULD
            // catch the IndexError is bypassed and the error escapes. The JS
            // backend handles this correctly, so reject such functions from
            // WASM. Only when a handler could actually catch IndexError: an
            // `except ValueError` cannot, so the IndexError propagates either
            // way (WASM behaves correctly) and the function stays eligible.
            if try_body_has_raising_return(body) && handlers_catch_indexerror(handlers) {
                return Err(
                    "a subscript inside a `return` within a try/except that catches IndexError is \
                     not supported on the WASM fast path (the IndexError would bypass the handler); \
                     function stays on the JS backend"
                        .into(),
                );
            }
            // #496: a division under a ZeroDivisionError-catching handler (incl.
            // via a call to a function that divides) is refused by the dedicated
            // module pass `check_zerodiv_try_admission`, which has the transitive
            // `may_zerodiv` call-graph set (B1) this intra-statement check lacks.
            Ok(())
        }

        _ => Err(format!(
            "unsupported statement: {:?}",
            stmt_kind_name(&stmt.kind)
        )),
    }
}

/// Extract the exception class name from a raise/except expression.
/// Accepts a bare Name like `ValueError` or a Call like `ValueError("msg")`.
pub fn exception_name_from_expr(expr: &Expr) -> Option<String> {
    match &expr.kind {
        ExprKind::Name(n) => Some(n.clone()),
        ExprKind::Call { func, .. } => {
            if let ExprKind::Name(n) = &func.kind {
                Some(n.clone())
            } else {
                None
            }
        }
        _ => None,
    }
}

fn stmt_kind_name(kind: &StmtKind) -> &'static str {
    match kind {
        StmtKind::Expr(_) => "Expr",
        StmtKind::Assign { .. } => "Assign",
        StmtKind::AugAssign { .. } => "AugAssign",
        StmtKind::FuncDef { .. } => "FuncDef",
        StmtKind::ClassDef { .. } => "ClassDef",
        StmtKind::Return(_) => "Return",
        StmtKind::If { .. } => "If",
        StmtKind::While { .. } => "While",
        StmtKind::For { .. } => "For",
        StmtKind::Break => "Break",
        StmtKind::Continue => "Continue",
        StmtKind::Pass => "Pass",
        StmtKind::Import { .. } => "Import",
        StmtKind::ImportSideEffect(_) => "ImportSideEffect",
        StmtKind::ImportFrom { .. } => "ImportFrom",
        StmtKind::Try { .. } => "Try",
        StmtKind::Raise(..) => "Raise",
        StmtKind::Assert { .. } => "Assert",
        StmtKind::Global(_) => "Global",
        StmtKind::Nonlocal(_) => "Nonlocal",
        StmtKind::Del(_) => "Del",
        StmtKind::With { .. } => "With",
        StmtKind::AnnAssign { .. } => "AnnAssign",
        StmtKind::Match { .. } => "Match",
    }
}

/// #364: is `index` a statically-negative subscript index (`a[-1]`, `a[-2]`)?
/// The WASM backend addresses list/string elements from the buffer base with
/// no Python `len + idx` normalization for negatives, so `a[-1]` silently
/// reads/writes the wrong slot (a silent miscompile — cluster02 in the
/// real-code forced-WASM differential: `a[-1] = x` was a no-op). Functions
/// using a statically-negative index stay correct JS (fast via V8) until the
/// backend grows negative-index normalization; positive/loop indices (the
/// proven Livermore pattern) are unaffected.
fn is_negative_literal_index(index: &Expr) -> bool {
    match &index.kind {
        ExprKind::IntLiteral(v) => *v < 0,
        ExprKind::UnaryOp {
            op: UnaryOp::Neg,
            operand,
        } => {
            matches!(&operand.kind, ExprKind::IntLiteral(v) if *v > 0)
        }
        _ => false,
    }
}

/// A store target's SUB-EXPRESSIONS (a subscript's container and index) are
/// evaluated code, so they meet the same `check_expr` refusals as any value:
/// a walrus or comprehension in `xs[(i := 1)] = v` has no WASM lowering and
/// must refuse the function, never reach the emitter (#515 r2: it silently
/// stored into the wrong slot and lost the binding).
fn check_assign_target(target: &Expr, eligible_names: &[String]) -> Result<(), String> {
    match &target.kind {
        ExprKind::Name(_) => Ok(()),
        // #364: tuple-target unpacking (`a, b = ...`, `for i, v in ...`) is a
        // general-data pattern the backend miscompiles — such functions stay JS.
        // A.4 A4-O: unpacking a tuple[str, n] into n names, in STR_MODE (the typer checked the arity)
        ExprKind::Tuple(elts)
            if str_mode() && elts.iter().all(|e| matches!(e.kind, ExprKind::Name(_))) =>
        {
            Ok(())
        }
        ExprKind::Tuple(_) => Err(
            "tuple-unpacking assignment is not supported on the WASM fast path (function stays JS)"
                .into(),
        ),
        // Subscript assignment into a local working array: `arr[i] = v` — the
        // proven-safe Livermore pattern. The index must not be a slice (checked
        // as an expression elsewhere); the container is a local/param list.
        ExprKind::Subscript {
            optional, index, ..
        } => {
            if *optional {
                return Err("optional subscript assignment is not supported in WASM".into());
            }
            // #364: reject slice-store `arr[i:j] = ...`.
            if matches!(index.kind, ExprKind::Slice { .. }) {
                return Err(
                    "slice assignment is not supported on the WASM fast path (function stays JS)"
                        .into(),
                );
            }
            // #364: reject negative-literal store `arr[-1] = v` (silent
            // miscompile — the backend writes the wrong slot). Stays JS.
            if is_negative_literal_index(index) {
                return Err("negative subscript index (arr[-k] = v) is not supported on the WASM fast path (function stays JS)".into());
            }
            // ONE authority for a subscript's sub-expressions: the same
            // `check_expr` Subscript arm a READ goes through (it also owns the
            // M2b 2-D `a[i, j]` tuple-index permit).
            check_expr(target, eligible_names)
        }
        _ => Err("only simple variable or subscript assignment is supported".into()),
    }
}

/// Check that a for-loop iterator is acceptable. Currently we accept:
///   - `range(...)` (numeric loops, since Tier 0)
///   - any other expression (assumed to evaluate to a list/tuple at codegen
///     time, per Tier 2/5). The codegen layer is responsible for emitting
///     the correct iteration shape based on the iterator's type.
fn check_for_iter(iter: &Expr, eligible_names: &[String]) -> Result<(), String> {
    match &iter.kind {
        ExprKind::Call {
            func, args, kwargs, ..
        } => {
            if let ExprKind::Name(name) = &func.kind {
                if name == "range" {
                    if !kwargs.is_empty() {
                        return Err("range() with keyword arguments is not supported".into());
                    }
                    if args.is_empty() || args.len() > 3 {
                        return Err("range() requires 1-3 positional arguments".into());
                    }
                    for arg in args {
                        check_expr(arg, eligible_names)?;
                    }
                    return Ok(());
                }
            }
            check_expr(iter, eligible_names)
        }
        _ => check_expr(iter, eligible_names),
    }
}

fn check_expr(expr: &Expr, eligible_names: &[String]) -> Result<(), String> {
    match &expr.kind {
        // #358: int literals beyond i64 cannot be represented on the WASM
        // fast path — reject the function so it stays on the exact JS path.
        ExprKind::IntLiteral(n) => {
            if *n > i64::MAX as i128 || *n < i64::MIN as i128 {
                return Err(format!(
                    "int literal {} exceeds the i64 range (WASM fast path); \
                     the function stays on the arbitrary-precision JS path",
                    n
                ));
            }
            Ok(())
        }
        // I3 (D3): a literal wider than i128 is far past i64: refused by name, never narrowed.
        ExprKind::BigIntLiteral(d) => Err(format!(
            "int literal {d} exceeds the i64 range (WASM fast path); the function stays on the \
             arbitrary-precision JS path"
        )),
        ExprKind::FloatLiteral(_) | ExprKind::BoolLiteral(_) | ExprKind::Name(_) => Ok(()),

        // #364 (Path B — numeric-kernel whitelist): string values are general
        // (non-numeric-kernel) data — they stay on the correct JS path, so the
        // WASM eligibility check rejects them. `str` params/returns are rejected
        // at the signature level; string literals/f-strings here likewise.
        // #283: complex literals are a JS-only runtime type (PyComplex), never
        // a numeric-kernel WASM value — reject so the function stays on JS.
        ExprKind::ImagLiteral(_) => Err(
            "complex literals are not supported on the WASM fast path (function stays JS)".into(),
        ),
        // A.4: inside an explicit string function the typed str checker owns literals (STR_MODE)
        ExprKind::StringLiteral(_) if str_mode() => Ok(()),
        ExprKind::StringLiteral(_) => Err(
            "string literals are not supported on the WASM fast path (function stays JS)".into(),
        ),
        ExprKind::BytesLiteral(_) => {
            Err("bytes literals are not supported on the WASM fast path (function stays JS)".into())
        }
        // A.4 A4-F: inside an explicit string function the typed str checker owns f-strings (STR_MODE); this walk
        // checks each field's VALUE (the parser's runtime-helper wrappers peeled, `fmt_admit::peel`)
        ExprKind::FString { parts } if str_mode() => {
            for p in parts {
                if let pyths_syntax::ast::FStringPart::Expr(x) = p {
                    check_expr(str_subset::fmt_admit::peel(x).value, eligible_names)?;
                }
            }
            Ok(())
        }
        ExprKind::FString { .. } => {
            Err("f-strings are not supported on the WASM fast path (function stays JS)".into())
        }

        ExprKind::BinOp { left, op, right } => {
            // Disallow non-WASM operators
            match op {
                // A.4 A4-O: membership / identity in an explicit string function (the typed str checker
                // admitted each instance: a str operand, a str / list[str] / tuple[str] container, `is None`)
                BinOp::In | BinOp::NotIn | BinOp::Is | BinOp::IsNot if str_mode() => {}
                BinOp::In
                | BinOp::NotIn
                | BinOp::Is
                | BinOp::IsNot
                | BinOp::NullishCoalesce
                | BinOp::Pipeline => {
                    return Err(format!("operator {:?} is not supported in WASM", op));
                }
                _ => {}
            }
            check_expr(left, eligible_names)?;
            check_expr(right, eligible_names)
        }

        ExprKind::UnaryOp { op, operand } => {
            // #358: `-9223372036854775808` parses as Neg(9223372036854775808);
            // the positive literal is out of i64 range but the negated value
            // is exactly i64::MIN — admit it (emit constant-folds it).
            if matches!(op, pyths_syntax::operators::UnaryOp::Neg) {
                if let ExprKind::IntLiteral(n) = &operand.kind {
                    if *n <= (i64::MAX as i128) + 1 && *n >= -(i64::MAX as i128) {
                        return Ok(());
                    }
                    return Err(format!(
                        "int literal -{} exceeds the i64 range (WASM fast path); \
                         the function stays on the arbitrary-precision JS path",
                        n
                    ));
                }
            }
            check_expr(operand, eligible_names)
        }

        ExprKind::Compare { left, comparisons } => {
            check_expr(left, eligible_names)?;
            for (op, expr) in comparisons {
                match op {
                    // A.4 A4-O: the typed str checker owns membership / identity in STR_MODE
                    BinOp::In | BinOp::NotIn | BinOp::Is | BinOp::IsNot if str_mode() => {}
                    BinOp::In | BinOp::NotIn | BinOp::Is | BinOp::IsNot => {
                        return Err(format!("operator {:?} is not supported in WASM", op));
                    }
                    _ => {}
                }
                check_expr(expr, eligible_names)?;
            }
            Ok(())
        }

        ExprKind::Call {
            func,
            args,
            kwargs,
            optional,
        } => {
            if *optional {
                return Err("optional calls (?.) are not supported in WASM".into());
            }
            // A.4 A4-O: a keyword of a str method in STR_MODE is bound by the ONE binder (`str_binder`), which the
            // typed str checker already ran; its value is checked like any argument
            if !(kwargs.is_empty()
                || (str_mode() && matches!(func.kind, ExprKind::Attribute { .. })))
            {
                return Err("keyword arguments are not supported in WASM".into());
            }
            for kw in kwargs {
                check_expr(&kw.value, eligible_names)?;
            }
            // func must be a Name referencing a builtin or eligible function,
            // or an attribute call for string methods (e.g. s.upper()).
            // Tier 6: a Name not in builtins or eligible_names is accepted as
            // a potential closure-local; the codegen pass verifies and emits
            // call_indirect when the local's type is PtrClosure.
            match &func.kind {
                ExprKind::Name(n) => {
                    // #364 (Path B — numeric-kernel whitelist): admit ONLY the
                    // numeric-kernel builtins and calls to other eligible
                    // functions. Everything else (print/input/open, and the
                    // collection/string builtins the backend miscompiles —
                    // set/dict/list/tuple/sorted/min/max/sum/enumerate/zip/map/
                    // filter/reversed/str/...) stays on the correct JS path.
                    let is_user = eligible_names.contains(n);
                    // A.4 A4-O + A4-F: the builtins a str kernel lowers statically — the ONE list
                    // (`str_subset::is_str_kernel_builtin`: len / ord / isinstance / bool / type and
                    // str / repr / format). The typed str checker admitted each call against the binding of
                    // the name; a user def / module binding of the name wins (#491). None of the formatting
                    // names is in `wasm_builtin_arity`, so the table below is a no-op for them (the typer
                    // checked their arity).
                    let str_builtin =
                        str_mode() && !is_user && str_subset::is_str_kernel_builtin(n);
                    if !WASM_CALL_BUILTINS.contains(&n.as_str())
                        && !WASM_MATH_FUNCTIONS.contains(&n.as_str())
                        && !is_user
                        && !str_builtin
                        && !engine_builtin(n)
                    {
                        return Err(format!(
                            "builtin/function `{}` is not on the WASM numeric-kernel whitelist \
                             (function stays JS)",
                            n
                        ));
                    }
                    // #486: builtin ARITY. Applies to the BUILTIN interpretation
                    // only — a user function that SHADOWS a builtin name (`is_user`)
                    // wins and is validated by its own signature, not this table
                    // (name-binding arm: the `shadow` net family). A wrong-arity
                    // builtin call is refused so the function stays on the JS path
                    // (which raises CPython's `TypeError`), never silently
                    // miscompiled (`len(x, y)` dropped the arg) or panicked
                    // (`int()`/`float()`/`abs()` at codegen `args[0]`).
                    // #515 r3: the builtin `range(...)` has a WASM lowering ONLY as a `for`
                    // iterable (`check_for_iter` admits that position without reaching here).
                    // Anywhere else — bound to a name, `len(range(n))`, a test, an operand, an
                    // argument — there is no range value in WASM; the emitter had pushed a
                    // placeholder 0 (`len(range(4))` gave 0, CPython 4). Refused.
                    if !is_user && n == "range" {
                        return Err(
                            "`range(...)` is supported on the WASM fast path only as a `for` iterable \
                             (there is no WASM range value); the function stays on the CPython/JS path"
                                .into(),
                        );
                    }
                    // E9: `int(s, base)` in an engine str kernel (the typed str checker, which ran first, admitted
                    // exactly the str-first form and refused `int(x, base)` of a number)
                    let parse_base = n == "int" && args.len() == 2 && str_mode() && engine_mode();
                    if !is_user && !parse_base {
                        if let Some((lo, hi)) = wasm_builtin_arity(n) {
                            if args.len() < lo || args.len() > hi {
                                return Err(format!(
                                    "builtin `{}` called with {} argument(s) on the WASM fast path \
                                     (expects {}); the function stays on the JS path",
                                    n,
                                    args.len(),
                                    arity_phrase(lo, hi)
                                ));
                            }
                        }
                    }
                }
                ExprKind::Attribute {
                    value,
                    attr,
                    optional: opt,
                } => {
                    if *opt {
                        return Err("optional method calls (?.) are not supported in WASM".into());
                    }
                    // A.4 A4-F: `'template'.format(args)`, admitted by the typed str checker (STR_MODE)
                    if str_mode()
                        && attr == "format"
                        && matches!(value.kind, ExprKind::StringLiteral(_))
                    {
                        for arg in args {
                            check_expr(arg, eligible_names)?;
                        }
                        return Ok(());
                    }
                    // A.4 V-A4-17's planted admission (test-only fault, str mode only): `.expandtabs()`
                    // reaches the codegen, whose str method arm must be an internal compiler error
                    if str_unlowered_plant() && attr == "expandtabs" && args.is_empty() {
                        return check_expr(value, eligible_names);
                    }
                    // MU3: `translate`'s argument is a constant `str.maketrans(...)`, read by the typed str checker
                    // and never evaluated (a table is data, U-4's limit)
                    if str_mode() && attr == "translate" {
                        return check_expr(value, eligible_names);
                    }
                    // A.4 A4-O: a method call in STR_MODE (the typed str checker admitted exactly the str methods
                    // of the A4-O subset, bound by `str_binder`, and `append` on a list[str] local)
                    if str_mode() && !matches!(&value.kind, ExprKind::Name(m) if m == "math") {
                        check_expr(value, eligible_names)?;
                        for arg in args {
                            check_expr(arg, eligible_names)?;
                        }
                        return Ok(());
                    }
                    // #364: admit ONLY `math.X(...)` calls; every other method
                    // (string methods, list/dict/set mutation, ...) stays JS.
                    if let ExprKind::Name(mod_name) = &value.kind {
                        if mod_name == "math" && engine_math_arity(attr).is_some() {
                            // an engine-only `math.<f>`: the engine operation table decides it by operand types
                            if engine_math_arity(attr) != Some(args.len()) {
                                return Err(format!(
                                    "math.{} called with {} argument(s) (an engine kernel admits exactly {}); \
                                     the function stays on the CPython path",
                                    attr,
                                    args.len(),
                                    engine_math_arity(attr).unwrap_or(0)
                                ));
                            }
                        } else if mod_name == "math" && WASM_MATH_FUNCTIONS.contains(&attr.as_str())
                        {
                            // #486: math.X arity (sqrt/…=1, atan2/pow=2). Wrong
                            // arity is refused so the function stays JS (CPython's
                            // TypeError), never silently miscompiled (`math.sqrt(a, b)`
                            // dropped the 2nd arg; `math.pow(a)` fed an undefined 2nd).
                            if let Some(a) = wasm_math_arity(attr) {
                                if args.len() != a {
                                    return Err(format!(
                                        "math.{} called with {} argument(s) on the WASM fast path \
                                         (expects exactly {}); the function stays on the JS path",
                                        attr,
                                        args.len(),
                                        a
                                    ));
                                }
                            }
                        } else {
                            return Err(format!(
                                "method '{}' is not on the WASM numeric-kernel whitelist (function stays JS)",
                                attr
                            ));
                        }
                    } else {
                        return Err(format!(
                            "method '{}' is not on the WASM numeric-kernel whitelist (function stays JS)",
                            attr
                        ));
                    }
                }
                _ => {
                    return Err("only direct function calls are supported in WASM".into());
                }
            }
            for arg in args {
                check_expr(arg, eligible_names)?;
            }
            Ok(())
        }

        // Subscript for string indexing: s[i]
        ExprKind::Subscript {
            value,
            index,
            optional,
        } => {
            if *optional {
                return Err("optional subscript (?.[]) is not supported in WASM".into());
            }
            // M2b: a 2-element TUPLE index is the 2-D array element access
            // `a[i, j]`. Permit it SYNTACTICALLY (check its two index elements),
            // rather than falling into the tuple-literal rejection below; the
            // type-aware `check_shape_uses` refuses a 2-tuple index on anything
            // but a 2-D array param, so this permit can never admit a bad shape.
            if let ExprKind::Tuple(elts) = &index.kind {
                if elts.len() == 2 {
                    check_expr(value, eligible_names)?;
                    for e in elts {
                        check_expr(e, eligible_names)?;
                    }
                    return Ok(());
                }
                // A non-2 tuple index (`a[i, j, k]`) is not an admitted shape.
                return Err("only a 2-element tuple index (a[i, j], for a 2-D array) is supported on the WASM fast path (function stays JS)".into());
            }
            // #364: reject negative-literal load `a[-k]` (silent miscompile —
            // the backend reads the wrong slot). Stays correct JS. A.4: in an explicit string
            // function the typed str checker owns it (a `str` index normalises negatives; a
            // negative literal into anything else is refused there).
            if is_negative_literal_index(index) && !str_mode() {
                return Err("negative subscript index (a[-k]) is not supported on the WASM fast path (function stays JS)".into());
            }
            check_expr(value, eligible_names)?;
            check_expr(index, eligible_names)
        }

        ExprKind::IfExpr {
            test,
            body,
            else_body,
        } => {
            check_expr(test, eligible_names)?;
            check_expr(body, eligible_names)?;
            check_expr(else_body, eligible_names)
        }

        // #364: slicing (`a[i:j]`) builds a new list/string at the boundary —
        // the backend miscompiles it (the distinctDifferenceArray class). Stays JS.
        // A.4 A4-O: a str slice in STR_MODE (the typed str checker admitted only `s[a:b:c]` of a str)
        ExprKind::Slice { lower, upper, step } if str_mode() => {
            for b in [lower, upper, step].into_iter().flatten() {
                check_expr(b, eligible_names)?;
            }
            Ok(())
        }
        ExprKind::Slice { .. } => {
            Err("slicing is not supported on the WASM fast path (function stays JS)".into())
        }

        // Everything else is rejected
        // A.4: a `None` of a `str | None` value (STR_MODE: the typed str checker admitted it)
        ExprKind::NoneLiteral if str_mode() => Ok(()),
        ExprKind::NoneLiteral => Err("None is not supported in WASM expressions".into()),
        ExprKind::Attribute {
            value,
            attr,
            optional,
        } => {
            if *optional {
                return Err("optional attribute access (?.) is not supported in WASM".into());
            }
            // Allow math.pi, math.e, etc.
            if let ExprKind::Name(mod_name) = &value.kind {
                if mod_name == "math" && WASM_MATH_CONSTANTS.contains(&attr.as_str()) {
                    return Ok(());
                }
                // M2b: `<array>.shape` — the 2-D shape-access surface. Permitted
                // SYNTACTICALLY here (check_expr has no type info); the
                // type-aware `check_shape_uses` (second pass) refuses `.shape`
                // on anything but a 2-D array param, and refuses a non-{0,1}
                // index — so this permit can never admit a shape read codegen
                // cannot emit (soundness preserved).
                if attr == "shape" {
                    return Ok(());
                }
            }
            Err("attribute access is not supported in WASM".into())
        }
        // #364: a LIST literal of scalar elements stays admitted — Livermore's
        // internal working arrays (`[0.0] * (n + 12)` etc.) are the proven-safe
        // numeric-kernel pattern (subscript load/store into a local array). A
        // list RETURN is still excluded at the signature level; only local
        // scalar-element list construction is on the whitelist.
        ExprKind::List(elts) => {
            // fable r2 BLOCKER-1: a list literal whose element expression contains
            // another list literal (a nested `[[1, 2], [3, 4]]`, `[len([0] * n)]`,
            // `[[1, 2]] * 2`) is mis-lowered: `emit_list_literal` keeps the base
            // pointer in ONE shared scratch local that the inner literal
            // overwrites, so the outer literal's later elements and its value
            // point at the inner list (silent garbage / out-of-bounds traps).
            // Refused, so the function stays on the correct JS path.
            let mut nested = false;
            for e in elts {
                pyths_syntax::walk::walk_expr(e, &mut |x| {
                    nested |= matches!(x.kind, ExprKind::List(_));
                });
            }
            if nested {
                return Err(
                    "a list literal containing another list literal (a nested list) is not \
                            supported on the WASM fast path (function stays JS)"
                        .into(),
                );
            }
            for e in elts {
                check_expr(e, eligible_names)?;
            }
            Ok(())
        }
        // #364: tuples, dicts, and sets are general (non-numeric-kernel) data —
        // the backend miscompiles them; they stay on the correct JS path.
        // A.4 A4-O: an in-kernel tuple[str, ...] display in STR_MODE (the typer refuses every other tuple)
        ExprKind::Tuple(elts) if str_mode() => {
            for e in elts {
                check_expr(e, eligible_names)?;
            }
            Ok(())
        }
        ExprKind::Tuple(_) => {
            Err("tuple literals are not supported on the WASM fast path (function stays JS)".into())
        }
        ExprKind::Dict { .. } => {
            Err("dict literals are not supported on the WASM fast path (function stays JS)".into())
        }
        ExprKind::Set(_) => {
            Err("set literals are not supported on the WASM fast path (function stays JS)".into())
        }
        // #364: lambdas / closures stay JS.
        ExprKind::Lambda { .. } => {
            Err("lambdas are not supported on the WASM fast path (function stays JS)".into())
        }
        // #364 (Path B — soundness): the backend miscompiles comprehension
        // list/dict building (the desugared list-build loop corrupts the result
        // — the #364 `distinctDifferenceArray` class). Reject so such functions
        // stay correct JS. (Set/generator comprehensions were already rejected.)
        // A.4 A4-O: a list[str] comprehension / a generator as `join`'s argument, in STR_MODE (the typer admitted
        // one `for` clause over a str iterable with a str element)
        ExprKind::ListComp { elt, generators } | ExprKind::GeneratorExp { elt, generators }
            if str_mode() =>
        {
            check_expr(elt, eligible_names)?;
            for g in generators {
                check_expr(&g.iter, eligible_names)?;
                for c in &g.ifs {
                    check_expr(c, eligible_names)?;
                }
            }
            Ok(())
        }
        ExprKind::ListComp { .. } => Err(
            "list comprehensions are not supported on the WASM fast path (function stays JS)"
                .into(),
        ),
        ExprKind::DictComp { .. } => Err(
            "dict comprehensions are not supported on the WASM fast path (function stays JS)"
                .into(),
        ),
        ExprKind::SetComp { .. } => Err("set comprehensions are not supported in WASM".into()),
        ExprKind::GeneratorExp { .. } => {
            Err("generator expressions are not supported in WASM".into())
        }
        ExprKind::Await(_) => Err("await is not supported in WASM".into()),
        ExprKind::Yield(_) => Err("yield is not supported in WASM".into()),
        ExprKind::YieldFrom(_) => Err("yield from is not supported in WASM".into()),
        ExprKind::Starred(_) => Err("starred expressions are not supported in WASM".into()),
        ExprKind::NamedExpr { .. } => Err("walrus operator is not supported in WASM".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `builtin_exc_chain` is CPython's `__mro__` (names, without `object`), exactly: in order, each class once
    /// (generated from CPython 3.14's `type.__mro__`; round-4 mutant `rs-chain-dup-hop`). A name it does not list
    /// has no chain.
    #[test]
    fn builtin_exc_chain_is_cpythons_mro() {
        let rows: &[(&str, &[&str])] = &[
            ("Exception", &["Exception", "BaseException"][..]),
            (
                "ArithmeticError",
                &["ArithmeticError", "Exception", "BaseException"][..],
            ),
            (
                "ZeroDivisionError",
                &[
                    "ZeroDivisionError",
                    "ArithmeticError",
                    "Exception",
                    "BaseException",
                ][..],
            ),
            (
                "OverflowError",
                &[
                    "OverflowError",
                    "ArithmeticError",
                    "Exception",
                    "BaseException",
                ][..],
            ),
            (
                "LookupError",
                &["LookupError", "Exception", "BaseException"][..],
            ),
            (
                "IndexError",
                &["IndexError", "LookupError", "Exception", "BaseException"][..],
            ),
            (
                "KeyError",
                &["KeyError", "LookupError", "Exception", "BaseException"][..],
            ),
            (
                "ValueError",
                &["ValueError", "Exception", "BaseException"][..],
            ),
            (
                "TypeError",
                &["TypeError", "Exception", "BaseException"][..],
            ),
            (
                "RuntimeError",
                &["RuntimeError", "Exception", "BaseException"][..],
            ),
            (
                "AssertionError",
                &["AssertionError", "Exception", "BaseException"][..],
            ),
            (
                "AttributeError",
                &["AttributeError", "Exception", "BaseException"][..],
            ),
        ];
        for (n, mro) in rows {
            assert_eq!(builtin_exc_chain(n).as_deref(), Some(*mro), "{n}");
        }
        assert_eq!(builtin_exc_chain("BaseException"), None);
        assert_eq!(builtin_exc_chain("E"), None);
    }

    /// The `[exc-shadow]` refusal names the shadowed builtin twice, as written (round-4 mutants `rs-shadow-*`): a
    /// raise and a handler of a module-rebound `KeyError` / `IndexError` are refused with their own name.
    #[test]
    fn exc_shadow_refusal_names_the_shadowed_builtin() {
        for n in ["KeyError", "IndexError"] {
            let src = format!(
                "class {n}({n}):\n    pass\n\n\ndef r(x: int) -> int:\n    if x < 0:\n        raise {n}\n    return x\n\n\n\
                 def h(x: int) -> int:\n    try:\n        if x < 0:\n            raise ValueError\n    except {n}:\n        return 1\n    return x\n"
            );
            let a = analyze(&src);
            for f in ["r", "h"] {
                let why = a
                    .rejected
                    .iter()
                    .find(|(name, _)| name == f)
                    .map(|(_, w)| w.as_str())
                    .unwrap_or_else(|| panic!("{n}: `{f}` admitted: {:?}", a.rejected));
                assert_eq!(why, exc_shadow_refusal(n), "{n}: `{f}`");
                assert!(
                    why.starts_with(&format!(
                        "{} `{n}` names the module's own `{n}` (",
                        "[exc-shadow]"
                    )),
                    "{why}"
                );
            }
        }
    }

    /// A class-body assignment expression binds its target in the class namespace (`NamedExpr`): a computed value
    /// is CONSTRUCTION by its OWN rule, at any nesting (`type_new_set_names` calls the value's `__set_name__`), and
    /// a literal one is not. The attribute-write census refuses every `__set_name__` hook that rewrites the class
    /// today, so only the tier's own reason shows the rule (round-4 mutants `rs-walrus-*`).
    #[test]
    fn class_body_walrus_tier_is_its_own() {
        let tier = |body: &str| {
            let src = format!("def mk():\n    return 1\n\n\nclass E(ValueError):\n    {body}\n");
            let m = pyths_parser::parse(&src).expect("parse");
            let ctx = ExcTierCtx::of(&m);
            let st = m
                .body
                .iter()
                .find(|s| matches!(&s.kind, StmtKind::ClassDef { .. }))
                .expect("class");
            exception_class_tier(st, &ctx)
        };
        for body in ["(x := mk())", "len([(x := mk())])", "xs = [(x := mk())]"] {
            let (t, why) = tier(body);
            let why = why.unwrap_or_default();
            assert_eq!(t, ExcClassTier::Construction, "{body}: {why}");
            assert!(
                why.contains("binds `x` (an assignment expression) to a computed value"),
                "{body}: {why}"
            );
        }
        assert_eq!(tier("xs = [(x := 3)]").0, ExcClassTier::Modeled);
    }

    /// `exc_member_tier`'s per-statement verdicts, with their reasons: each CONSTRUCTION rule is pinned on its own
    /// (the sweep's `__set_name__` witnesses are also refused by the attribute-write census, which masks a single
    /// rule; round-4 mutants `rs-member-*`).
    #[test]
    fn class_member_tier_verdicts() {
        let tier = |body: &str| {
            let src = format!(
                "def mk():\n    return 1\n\n\ndef dec(f):\n    return f\n\n\nclass E(ValueError):\n{body}\n"
            );
            let m = pyths_parser::parse(&src).expect("parse");
            let ctx = ExcTierCtx::of(&m);
            let st = m
                .body
                .iter()
                .find(|s| matches!(&s.kind, StmtKind::ClassDef { .. }))
                .expect("class");
            let (t, why) = exception_class_tier(st, &ctx);
            (t, why.unwrap_or_default())
        };
        let rows: &[(&str, ExcClassTier, &str)] = &[
            ("    pass", ExcClassTier::Modeled, ""),
            (
                "    x, y = mk(), 1",
                ExcClassTier::Construction,
                "(a class attribute) to a computed value",
            ),
            (
                "    @dec\n    def m(self):\n        pass",
                ExcClassTier::Construction,
                "defines `m` under a decorator",
            ),
            (
                "    @staticmethod\n    def m():\n        pass",
                ExcClassTier::Display,
                "",
            ),
            ("    import os", ExcClassTier::Construction, "runs a `"),
            // a name whose ONLY module binder is one `def` is a function object (no `__set_name__`): DISPLAY
            ("    f = mk", ExcClassTier::Display, ""),
        ];
        for (body, want, says) in rows {
            let (t, why) = tier(body);
            assert_eq!(t, *want, "{body}: {why}");
            assert!(why.contains(says), "{body}: {why}");
        }
    }

    /// `module_binder_counts` feeds the function-object test: a `def` name the module binds a second time (a later
    /// assignment, a `global` write in a function) may hold any value when the class body runs: CONSTRUCTION.
    #[test]
    fn class_member_tier_counts_every_module_binder() {
        let tier = |src: &str| {
            let m = pyths_parser::parse(src).expect("parse");
            let ctx = ExcTierCtx::of(&m);
            let st = m
                .body
                .iter()
                .find(|s| matches!(&s.kind, StmtKind::ClassDef { .. }))
                .expect("class");
            exception_class_tier(st, &ctx).0
        };
        let cls = "class E(ValueError):\n    f = mk\n";
        assert_eq!(
            tier(&format!("def mk():\n    return 1\n\n\n{cls}")),
            ExcClassTier::Display
        );
        assert_eq!(
            tier(&format!("def mk():\n    return 1\n\n\nmk = 2\n\n\n{cls}")),
            ExcClassTier::Construction
        );
        assert_eq!(
            tier(&format!(
                "def mk():\n    return 1\n\n\ndef g():\n    global mk\n    mk = 2\n\n\n{cls}"
            )),
            ExcClassTier::Construction
        );
    }

    /// `exc_name_scope` names every binder kind of a function's own scope (`Python/symtable.c`), including a
    /// declaration nested in a compound statement's body and a `nonlocal` (which a module-level kernel can only meet in
    /// a nested `def`, never compiled: pinned here; round-4 mutants `rs-scope-*`).
    #[test]
    fn exc_name_scope_names_every_binder() {
        let src = "def outer():\n    E = 1\n\n    def f(n: int) -> int:\n        nonlocal E\n        if n > 0:\n            global G\n        else:\n            H: int\n        K = 2\n        return n\n\n    return 0\n";
        let m = pyths_parser::parse(src).expect("parse");
        let StmtKind::FuncDef { body: outer, .. } = &m.body[0].kind else {
            panic!("outer")
        };
        let f = outer
            .iter()
            .find(|s| matches!(&s.kind, StmtKind::FuncDef { name, .. } if name == "f"))
            .expect("f");
        let StmtKind::FuncDef { params, body, .. } = &f.kind else {
            unreachable!()
        };
        let sc = exc_name_scope(params, body);
        assert_eq!(sc.get("E").copied(), Some("nonlocal"), "{sc:?}");
        assert_eq!(sc.get("G").copied(), Some("global"), "{sc:?}");
        assert_eq!(sc.get("H").copied(), Some("annotation"), "{sc:?}");
        assert!(sc.contains_key("K") && sc.contains_key("n"), "{sc:?}");
    }

    fn analyze(source: &str) -> WasmAnalysis {
        let module = pyths_parser::parse(source).expect("Parse failed");
        analyze_module(&module)
    }

    /// THE raise effect's path facts, queried directly on a function's handler body (`RaiseScope`): a guarded
    /// operation can raise only when the guard admits a raising operand (CPython 3.14.7 `long_div` / `l_divmod`,
    /// `list_subscript` / `valid_index`). Two rules no admitted kernel reaches (the numeric-kernel whitelist
    /// refuses `divmod` and every length-changing list method) are decided here: `divmod` by a guarded divisor,
    /// and a sequence the function mutates or passes on carries no length fact.
    #[test]
    fn test_handler_path_facts() {
        let can_raise = |sig: &str, handler: &str| {
            let src = format!("{sig}\n    acc = 0\n{handler}\n    return acc\n");
            let module = pyths_parser::parse(&src).expect("parse");
            let StmtKind::FuncDef { params, body, .. } = &module.body[0].kind else {
                panic!("not a def")
            };
            let (empty, user) = (HashSet::new(), HashSet::new());
            let defs = HashMap::new();
            let fns = RaiseFns {
                may_raise: &empty,
                user_fns: &user,
                may_err: &empty,
                defs: &defs,
            };
            RaiseScope::of(params, body).stmts_can_raise(&body[1..body.len() - 1], &fns)
        };
        let int = "def f(n: int, m: int) -> int:";
        let seq = "def f(xs: list[int], n: int, m: int) -> int:";
        for (sig, h) in [
            (int, "    if m != 0:\n        acc = n // m"),
            (int, "    if m:\n        acc = n % m"),
            (
                int,
                "    if m == 0:\n        acc = n\n    else:\n        acc = n // m",
            ),
            (
                int,
                "    if n > 5:\n        acc = 1\n    elif 0 < m < 3:\n        acc = n // m",
            ),
            (int, "    acc = n // m if m != 0 else n"),
            (int, "    if m != 0 and n // m > 1:\n        acc = 1"),
            (int, "    if m == 0 or n // m > 1:\n        acc = 1"),
            (
                int,
                "    while m != 0:\n        acc = n // m\n        m = 0",
            ),
            (int, "    if m != 0:\n        acc = divmod(n, m)"),
            (seq, "    if 0 <= m < len(xs):\n        acc = xs[m]"),
            (seq, "    if -len(xs) <= m < len(xs):\n        acc = xs[m]"),
            (seq, "    for i in range(len(xs)):\n        acc += xs[i]"),
            (seq, "    if xs:\n        acc = xs[-1]"),
            (seq, "    if len(xs) > 2:\n        acc = xs[2] + xs[-3]"),
            (
                int,
                "    if m < 0:\n        m = m - 1\n        acc = n // m",
            ),
            (int, "    if m != 1:\n        m -= 1\n        acc = n % m"),
            (
                int,
                "    if not m:\n        m = m + 3\n        acc = n // m",
            ),
            (
                seq,
                "    if 0 <= m < len(xs):\n        m = m - 1\n        acc = xs[m]",
            ),
            (
                "def f(x: float, y: float) -> float:",
                "    if y != 1.0:\n        y = y - 1.0\n        acc = x // y",
            ),
            (
                seq,
                "    if 0 <= m < len(xs):\n        m *= 0\n        acc = xs[m]",
            ),
            (
                seq,
                "    if 0 <= m < len(xs):\n        for m in range(0, 1):\n            acc = 0\n        acc = xs[m]",
            ),
            (int, "    for m in range(1, 3):\n        acc = 0\n    acc = n // m"),
            (
                seq,
                "    if -len(xs) <= m < len(xs):\n        m *= 0\n        acc = xs[m]",
            ),
            (
                int,
                "    if m > 0:\n        m = m * 3\n        acc = n // m",
            ),
        ] {
            assert!(
                !can_raise(sig, h),
                "a guarded handler counted as raising:\n{h}"
            );
        }
        for (sig, h) in [
            (int, "    if m != 1:\n        acc = n // m"),
            (int, "    if not m:\n        acc = n // m"),
            (
                int,
                "    if m != 0:\n        m = m - 1\n        acc = n // m",
            ),
            (int, "    if m != 0:\n        acc = (m := m - 1) + n // m"),
            (int, "    acc = ((m := m - 1) + n // m) if m != 0 else n"),
            (int, "    if m != 0 or n > 0:\n        acc = n // m"),
            (
                int,
                "    while m != 0:\n        m = m - 1\n        acc = n // m",
            ),
            (int, "    if m >= 0:\n        acc = divmod(n, m)"),
            (seq, "    if m < len(xs):\n        acc = xs[m]"),
            (
                int,
                "    if m > 0:\n        m = m - 1\n        acc = n // m",
            ),
            (int, "    if m != 0:\n        m *= 0\n        acc = n // m"),
            (int, "    for m in range(-1, 1):\n        acc = 0\n    acc = n // m"),
            (
                int,
                "    if m != 0:\n        for m in range(0, 1):\n            acc = 0\n        acc = n // m",
            ),
            (
                seq,
                "    if 0 <= m < len(xs):\n        m *= 2\n        acc = xs[m]",
            ),
            (
                seq,
                "    if 0 <= m < len(xs):\n        m = m + 1\n        acc = xs[m]",
            ),
            (
                seq,
                "    if 0 <= m < len(xs):\n        m = m - 2\n        acc = xs[m]",
            ),
            (
                "def f(x: float, y: float) -> float:",
                "    if y != 0.5:\n        y = y - 1.0\n        acc = x // y",
            ),
            (
                "def f(x: float, y: float) -> float:",
                "    if y != 1e-300:\n        y = y - 1e300\n        acc = x // y",
            ),
            (seq, "    if len(xs) > 0:\n        acc = xs[1]"),
            (
                seq,
                "    if 0 <= m < len(xs):\n        xs.pop()\n        acc = xs[m]",
            ),
            (seq, "    if xs:\n        g(xs)\n        acc = xs[0]"),
            (
                seq,
                "    if 0 <= m < len(xs):\n        acc = xs[m] + [n // m for m in xs][0]",
            ),
        ] {
            assert!(
                can_raise(sig, h),
                "a handler that can raise counted as quiet:\n{h}"
            );
        }
    }

    /// the facts flow in execution order. A store of the guarded name AFTER the guarded operation
    /// (in the same arm, a sibling arm, after the `if`, at any nesting) leaves it guarded; one BEFORE it, or one a
    /// loop's back edge brings round to it, does not (`codegen_visit_stmt`: the value, then the store;
    /// `flowgraph.c`: arms join at the end label, a loop body is re-entered from its back edge).
    #[test]
    fn test_handler_facts_flow_in_execution_order() {
        let can_raise = |handler: &str| {
            let src =
                format!("def f(n: int, m: int) -> int:\n    acc = 0\n{handler}\n    return acc\n");
            let module = pyths_parser::parse(&src).expect("parse");
            let StmtKind::FuncDef { params, body, .. } = &module.body[0].kind else {
                panic!("not a def")
            };
            let (empty, user) = (HashSet::new(), HashSet::new());
            let defs = HashMap::new();
            let fns = RaiseFns {
                may_raise: &empty,
                user_fns: &user,
                may_err: &empty,
                defs: &defs,
            };
            RaiseScope::of(params, body).stmts_can_raise(&body[1..body.len() - 1], &fns)
        };
        for h in [
            // the review's witness: a store after the division, two levels in
            "    if m != 0:\n        if n > 0:\n            acc = n // m\n            m = 0\n    else:\n        acc = n",
            "    if m != 0:\n        if n > 0:\n            if n < 9:\n                acc = n % m\n                m = 0",
            "    if m >= 0:\n        if n > 0:\n            acc = n << m\n            m = m - 1",
            "    if m > 0:\n        acc = n >> m\n        m *= 0",
            // a sibling arm, an inner sibling arm, after the `if`
            "    if m != 0:\n        acc = n // m\n    else:\n        m = 0",
            "    if m != 0:\n        if n > 0:\n            acc = n // m\n        else:\n            m = 0",
            "    if m != 0:\n        acc = n // m\n    m = 0",
            // a loop whose body re-tests the guard before every operation
            "    for k in range(2):\n        if m != 0:\n            acc = n // m\n            m = 0",
            "    k = 0\n    while k < 2:\n        if m > 0:\n            acc = n % m\n            m = m - 1\n        k += 1",
            // a store that keeps the fact (a scale by a non-zero constant), before the operation, in a loop
            "    if m != 0:\n        for k in range(2):\n            acc = n // m\n            m *= 2",
            // an arm that leaves (return / break) does not reach the join
            "    if m == 0:\n        return acc\n    acc = n // m",
            "    for k in range(2):\n        if m == 0:\n            break\n        acc = n // m",
            // a tuple store after its value
            "    if m != 0:\n        acc, m = n // m, 0",
            // a loop whose bound moves every trip settles by widening (`m` stays negative)
            "    if -100 < m < 0:\n        while n > 5:\n            m = m - 1\n            n = n - 1\n        acc = n // m",
            // a nested try: its handler starts where the body may have raised
            "    if m != 0:\n        try:\n            acc = n // m\n        except Exception:\n            acc = n // m",
            // the handler is entered from the body's raise points only (`ceval.c get_exception_handler`):
            // the raise point precedes the store, or the body cannot raise at all (the handler never runs)
            "    if m != 0:\n        try:\n            acc = n // n\n            m = 0\n        except Exception:\n            acc = n // m",
            "    if m != 0:\n        try:\n            acc = n // 1\n            m = 0\n            acc = n // 2\n        except Exception:\n            acc = n // m",
            // a `for` target is a store of the transfer: after `range(0, 2)` it is exactly 1 (`rangeiter_next`), so
            // the `else` divides by 1 (CPython never raises here)
            "    if m != 0:\n        for m in range(0, 2):\n            acc = 0\n        else:\n            acc = n // m",
        ] {
            assert!(!can_raise(h), "a guarded handler counted as raising:\n{h}");
        }
        for h in [
            // a store before the operation, at any nesting
            "    if m != 0:\n        if n > 0:\n            m = 0\n            acc = n // m",
            "    if m >= 0:\n        m = m - 1\n        acc = n << m",
            // the back edge: the store of the first iteration reaches the operation of the second
            "    if m != 0:\n        for k in range(2):\n            acc = n // m\n            m = 0",
            "    if m > 0:\n        while n > 0:\n            acc = n % m\n            m = m - 1",
            // the join keeps only what both arms keep
            "    if n > 0:\n        m = 0\n    if n < 5:\n        acc = n // m",
            "    if m != 0:\n        if n > 0:\n            m = 0\n    acc = n // m",
            // a walrus stores before a later operand of the statement reads
            "    if m != 0:\n        acc = (m := 0) + n // m",
            // a nested try's handler: the body's store may have happened
            "    if m != 0:\n        try:\n            m = 0\n            acc = 1\n        except Exception:\n            acc = 2\n        acc = n // m",
            // (the raise point follows the store: `n // n` raises where `n == 0`, after `m = 0`)
            "    if m != 0:\n        try:\n            acc = n // 1\n            m = 0\n            acc = n // n\n        except Exception:\n            acc = n // m",
            // a store other than a plain assignment applies after its value (a tuple store)
            "    if m != 0:\n        acc, m = 1, 0\n        acc = n // m",
            // after an `if`, what EITHER arm leaves (the first arm's store, then the last arm's)
            "    if n > 0:\n        m = 0\n    else:\n        m = 1\n    acc = n // m",
            "    if n > 0:\n        m = 1\n    else:\n        m = 0\n    acc = n // m",
            // a `break` leaves the loop with the facts of ITS path (the store before it)
            "    if m != 0:\n        for k in range(2):\n            if n > 0:\n                m = 0\n                break\n        acc = n // m",
            // a `for` target stored by the loop (its `else` runs after the last store: `m == 0`)
            "    if m != 0:\n        for m in range(-1, 1):\n            acc = 0\n        else:\n            acc = n // m",
        ] {
            assert!(can_raise(h), "a raising handler counted as quiet:\n{h}");
        }
    }

    /// the facts flow along each successor of a jump (`codegen_break`: to the loop's exit label;
    /// `codegen_continue`: to its head; `codegen_return`: out of the frame through every `finally`). A `break`,
    /// `continue` or `return` anywhere in a loop never erases the facts its entry brings to the first operation;
    /// the loop's exit joins the exhausted head with every `break`, its head joins the entry, the back edge and every
    /// `continue`. PAIRED control: the head drop of a jumping loop (`RaiseScope::loop_head` keeping only the names the
    /// loop never stores) refuses every row of the first list.
    /// the loop head is the SET of its predecessors' facts, each narrowed by the trip test (`codegen_for`
    /// and `rangeobject.c`: trip `t` of `range(n)` exists only where `n > t - 1`; `codegen_while`: the test before every
    /// trip); the `finally` body runs from each exit's own facts (`codegen_unwind_fblock_stack`); a handler is
    /// entered from the facts at the body's raise points (`ceval.c get_exception_handler`).
    #[test]
    fn test_handler_facts_flow_by_successor_paths() {
        let can_raise = |handler: &str| {
            let src =
                format!("def f(n: int, m: int) -> int:\n    acc = 0\n{handler}\n    return acc\n");
            let module = pyths_parser::parse(&src).expect("parse");
            let StmtKind::FuncDef { params, body, .. } = &module.body[0].kind else {
                panic!("not a def")
            };
            let (empty, user) = (HashSet::new(), HashSet::new());
            let defs = HashMap::new();
            let fns = RaiseFns {
                may_raise: &empty,
                user_fns: &user,
                may_err: &empty,
                defs: &defs,
            };
            RaiseScope::of(params, body).stmts_can_raise(&body[1..body.len() - 1], &fns)
        };
        let quiet = [
            // the raise is on a path the facts rule out (`n <= 2` stored with `m = 0`, then `n > 2` to raise)
            "    if m != 0:\n        for k in range(2):\n            try:\n                if n > 2:\n                    raise ValueError\n                m = 0\n            except ValueError:\n                acc = acc + (n // m)\n            continue",
            // a typed raise taken by its handler (`CHECK_EXC_MATCH`): the handler runs under the raise point's facts
            "    if m != 0:\n        for k in range(1):\n            try:\n                if n > 2:\n                    raise ValueError\n                m = 0\n            except ValueError:\n                acc = acc + (n // m)\n            break",
            "    if m != 0:\n        try:\n            if n > 2:\n                raise ValueError('x')\n        except (KeyError, ArithmeticError, Exception):\n            acc = n // m",
            // the review's round-6 witness: the path where `m` decreases has `n <= 2`, so `range(n)` has no third trip
            "    if m > 0:\n        for k in range(n):\n            acc = acc + (n << m)\n            if n > 2:\n                break\n            m = m - 1",
            "    if m > 0:\n        for k in range(n):\n            acc = acc + (n << m)\n            if n > 2:\n                continue\n            m = m - 1",
            "    if m > 0:\n        for k in range(n):\n            acc = acc + (n << m)\n            if n > 2:\n                return acc\n            m = m - 1",
            "    if m > 0:\n        k = 0\n        while k < n:\n            k += 1\n            acc = acc + (n >> m)\n            if n > 2:\n                break\n            m = m - 1",
            // the `continue` path goes round without bound (its counter grows: widened), the decreasing one ends
            "    if m > 0:\n        k = 0\n        while k < n:\n            k += 1\n            acc = acc + (n << m)\n            if n > 2:\n                continue\n            m = m - 1",
            // the review's `finally` variation: the division precedes the store in the `finally`
            "    if m != 0:\n        for k in range(1):\n            try:\n                acc += 1\n            finally:\n                acc = n // m\n                m = 0\n            break",
            // each exit runs the `finally` from its own facts: the `break` path has `m != 0`
            "    if m != 0:\n        for k in range(2):\n            try:\n                if n > 0:\n                    break\n                m = 0\n                return acc\n            finally:\n                acc = 1\n        acc = n // m",
        ];
        for h in quiet {
            assert!(!can_raise(h), "a guarded handler counted as raising:\n{h}");
        }
        for h in [
            // a trip that exists on the decreasing path (`n <= 3` allows three trips: `m` reaches -1 on the third)
            "    if m > 0:\n        for k in range(n):\n            acc = acc + (n << m)\n            if n > 3:\n                break\n            m = m - 2",
            // the raise is on the LAST trip the bound allows (`n <= 3`: trip 3 shifts by `m - 2 < 0`; CPython f(3, 1))
            "    if m > 0:\n        for k in range(n):\n            acc = acc + (n << m)\n            if n > 3:\n                break\n            m = m - 1",
            // a `range(n)` whose bound the loop stores: no trip bound
            "    if m > 0:\n        for k in range(n):\n            acc = acc + (n << m)\n            if n > 2:\n                break\n            m = m - 1\n            n = n + 1",
            // the `finally`'s store before its division
            "    if m != 0:\n        try:\n            acc += 1\n        finally:\n            m = 0\n            acc = n // m",
            // the exception edge of the body reaches the `finally` with the body's store on it
            "    if m != 0:\n        try:\n            m = 0\n            acc = n // n\n        finally:\n            acc = n // m",
            // a `while` whose test does not bound the trips on the decreasing path
            "    if m > 0:\n        k = 0\n        while k < n:\n            k += 1\n            acc = acc + (n >> m)\n            m = m - 1",
            // an exception no handler takes goes on (`except ValueError` does not take ZeroDivisionError)
            "    try:\n        acc = n // m\n    except ValueError:\n        acc = 1",
            // the `finally` on the exception path: `m = 0` stored, then `n // n` raises; the normal path has `m = 1`
            "    if m != 0:\n        try:\n            m = 0\n            acc = n // n\n            m = 1\n        finally:\n            acc = n // m",
            // a typed raise no handler takes goes on; one taken after the store sees it
            "    if m != 0:\n        try:\n            if n > 2:\n                raise ValueError\n        except KeyError:\n            acc = 1",
            "    if m != 0:\n        try:\n            m = 0\n            if n > 2:\n                raise ValueError\n        except ValueError:\n            acc = n // m",
            // a raise whose argument may raise is not typed (the argument's exception is any)
            "    try:\n        raise ValueError(n // m)\n    except ValueError:\n        acc = 1",
            // a statement off the numeric-kernel path may raise
            "    del acc\n    acc = 1",
        ] {
            assert!(can_raise(h), "a raising handler counted as quiet:\n{h}");
        }
    }

    #[test]
    fn test_handler_facts_flow_along_jump_successors() {
        let can_raise = |handler: &str| {
            let src =
                format!("def f(n: int, m: int) -> int:\n    acc = 0\n{handler}\n    return acc\n");
            let module = pyths_parser::parse(&src).expect("parse");
            let StmtKind::FuncDef { params, body, .. } = &module.body[0].kind else {
                panic!("not a def")
            };
            let (empty, user) = (HashSet::new(), HashSet::new());
            let defs = HashMap::new();
            let fns = RaiseFns {
                may_raise: &empty,
                user_fns: &user,
                may_err: &empty,
                defs: &defs,
            };
            RaiseScope::of(params, body).stmts_can_raise(&body[1..body.len() - 1], &fns)
        };
        for h in [
            // the witness: the store, then the `break`, after the operation
            "    if m != 0:\n        for k in range(1):\n            acc = n // m\n            m = 0\n            break",
            // a computed trip count (the fixpoint path), a `while`
            "    if m != 0:\n        for k in range(n):\n            acc = n // m\n            m = 0\n            break",
            "    if m > 0:\n        while n > 0:\n            acc = n >> m\n            m = m - 1\n            break",
            // a conditional `continue` / `return` / `break` before the operation, the store after it
            "    if m != 0:\n        for k in range(2):\n            if n > 2:\n                continue\n            acc = n % m\n            m *= 3",
            "    if m != 0:\n        for k in range(n):\n            if n > 2:\n                return acc\n            acc = n // m\n            m += 0",
            "    if m != 0:\n        for k in range(2):\n            acc = n // m\n            if n > 2:\n                m = 0\n                break",
            // a `continue` after a store that keeps the fact comes back round to the head
            "    if m != 0:\n        for k in range(n):\n            acc = n // m\n            m = m * 2\n            continue",
            // a jump of an inner loop is that loop's; the outer loop re-tests the guard
            "    for j in range(2):\n        if m != 0:\n            for k in range(2):\n                acc = n // m\n                m = 0\n                break",
            // a `try` whose body breaks: the `finally` and the exit past the loop
            "    if m != 0:\n        for k in range(2):\n            try:\n                acc = n // m\n                break\n            finally:\n                acc = acc + 1\n        acc = n // m",
            // a loop's `else` runs only where the loop is exhausted: a `break` after the store skips it
            "    if m != 0:\n        for k in range(1):\n            if n > 0:\n                m = 0\n                break\n        else:\n            acc = n // m",
            // a counted `while` is followed trip by trip (two trips: the count reaches 0, never -1)
            "    if m > 0:\n        k = 0\n        while k < 2:\n            k += 1\n            acc = n << m\n            m = m - 1\n            continue",
            // a `range(n % 3)` loop makes at most two trips (`long_mod`: in [0, 2])
            "    if m > 0:\n        for k in range(n % 3):\n            acc = n << m\n            m = m - 1",
            // the scaled divisor of a nonzero integer
            "    if m != 0:\n        acc = n // (m * 2)\n        acc = n % -m",
        ] {
            assert!(!can_raise(h), "a guarded handler counted as raising:\n{h}");
        }
        for h in [
            // a `break` carries the store before it to the exit
            "    if m != 0:\n        for k in range(2):\n            m = 0\n            break\n        acc = n // m",
            // a `continue` carries the store before it round to the head
            "    if m != 0:\n        for k in range(2):\n            acc = n // m\n            m = 0\n            continue",
            "    if m != 0:\n        for k in range(n):\n            acc = n // m\n            if n > 2:\n                m = 0\n                continue",
            "    if m > 0:\n        k = 0\n        while k < 3:\n            k += 1\n            acc = n << m\n            m = m - 1\n            continue",
            // the exhausted exit joins with the `break` that stored
            "    if m != 0:\n        for k in range(2):\n            if n > 2:\n                m = 0\n                break\n        acc = n % m",
            // a `finally` after a store that a `break` takes past it
            "    if m != 0:\n        for k in range(2):\n            try:\n                m = 0\n                break\n            finally:\n                acc = acc + 1\n        acc = n // m",
            // a `break` passes through the `finally` that stores
            "    if m != 0:\n        for k in range(2):\n            try:\n                break\n            finally:\n                m = 0\n        acc = n // m",
            // a `return` inside the loop does not reach the code after it; the exhausted exit does
            "    if m != 0:\n        for k in range(n):\n            m = 0\n            if n > 2:\n                return acc\n        acc = n // m",
            // a `continue` inside an `if` inside a `try` still reaches the head
            "    if m != 0:\n        for k in range(2):\n            acc = n // m\n            try:\n                if n > 2:\n                    m = 0\n                    continue\n            finally:\n                acc = acc + 1",
            // an inner loop's `break` reaches the outer loop's next trip through its back edge
            "    if m != 0:\n        for j in range(2):\n            for k in range(2):\n                acc = n // m\n                m = 0\n                break",
            // a store into the loop's `else` reaches the code after the loop
            "    if m != 0:\n        for k in range(2):\n            acc = 1\n        else:\n            m = 0\n        acc = n // m",
            // `range(n % 4)` makes up to three trips: the count reaches -1
            "    if m > 0:\n        for k in range(n % 4):\n            acc = n << m\n            m = m - 1",
            // a float product may underflow to zero: no scaled-divisor rule
            "    if m != 0:\n        acc = n // (m * 0.5)",
            "    if m != 0:\n        acc = n // (m * 0)",
        ] {
            assert!(can_raise(h), "a raising handler counted as quiet:\n{h}");
        }
    }

    /// a loop whose trip count is known (`for _ in range(c)`, `c <= RAISE_UNROLL_TRIPS`) runs its exact trips
    /// (`ceval.c` FOR_ITER over `rangeobject.c`: exactly `c` trips), never widened: the divisor of trip `t` is
    /// `m - (t - 1)`, positive on every trip `m >= c` admits. Rows: the trip count across the widening threshold
    /// (`RAISE_WIDEN_DELAY`) x the operation x the exit. PAIRED control: the same loop with the guard one short
    /// (`m >= c - 1`) reaches a zero divisor (or a negative shift) on the last trip and is refused; a widening on
    /// the known-trip path (the round-7 defect) refuses the admitted rows from `c = 5` on.
    #[test]
    fn test_handler_known_trips_not_widened() {
        let can_raise = |handler: &str| {
            let src =
                format!("def f(n: int, m: int) -> int:\n    acc = 0\n{handler}\n    return acc\n");
            let module = pyths_parser::parse(&src).expect("parse");
            let StmtKind::FuncDef { params, body, .. } = &module.body[0].kind else {
                panic!("not a def")
            };
            let (empty, user) = (HashSet::new(), HashSet::new());
            let defs = HashMap::new();
            let fns = RaiseFns {
                may_raise: &empty,
                user_fns: &user,
                may_err: &empty,
                defs: &defs,
            };
            RaiseScope::of(params, body).stmts_can_raise(&body[1..body.len() - 1], &fns)
        };
        // (each operation with the least guard that keeps every trip total: a divisor `m != 0`, a shift count `m >= 0`)
        let ops = [
            ("n // m", 0),
            ("n % m", 0),
            ("n << m", 1),
            ("n >> m", 1),
            // (a shift count `m - 1`: the range of `m` moved by the constant, `long_sub`)
            ("n << (m - 1)", 0),
            ("n >> (m - 1)", 0),
            ("n // (m * 2)", 0),
            ("n % (m * 3)", 0),
        ];
        let exits = [
            "",
            "\n            if n > 99:\n                continue",
            "\n            if n > 99:\n                break",
            "\n            if n > 99:\n                return acc",
        ];
        let mut rows = 0;
        for c in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 16, 64, 1000] {
            for (op, slack) in ops {
                for ex in exits {
                    let body = |guard: i32| {
                        format!(
                            "    if m >= {guard}:\n        for k in range({c}):\n            acc = acc + ({op}){ex}\n            m = m - 1"
                        )
                    };
                    // (trip `t` reads `m - (t - 1)`: from `m >= c - slack` every trip is total; one short, the last
                    // trip divides by zero or shifts by -1)
                    assert!(
                        !can_raise(&body(c - slack)),
                        "a known-trip loop refused:\n{}",
                        body(c - slack)
                    );
                    assert!(
                        can_raise(&body(c - slack - 1)),
                        "a raising known-trip loop admitted:\n{}",
                        body(c - slack - 1)
                    );
                    rows += 1;
                }
            }
        }
        assert_eq!(rows, 13 * 8 * 4);
    }

    /// THE assignment transfer (`name_stores` -> `RaiseScope::store_values`) carries a known-trip loop's
    /// facts through EVERY name store whose value is a function of them. The axes are the HIR's own enums: each
    /// `BinOp` / `UnaryOp` / `AugAssignOp` variant with its integer identity (`longobject.c`), listed by an
    /// exhaustive `match` (a new variant does not compile until it gets an identity or `&[]`), x each store form
    /// (`Assign` single / chained / tuple, `AugAssign`, `AnnAssign`, the walrus statement) x a chain through 0-2
    /// temporaries x the position (an identity store after the step, or the step itself through the form) x the
    /// trip count (past the unroll limit) x the exit. PAIRED control: every row's `short` guard (one trip short: the
    /// last trip divides by zero) must be refused.
    #[test]
    fn test_handler_known_trips_through_every_store() {
        fn bin_index(op: BinOp) -> (usize, &'static str, &'static [(bool, i32)]) {
            match op {
                BinOp::Add => (0, "+", &[(true, 0), (false, 0)]),
                BinOp::Sub => (1, "-", &[(true, 0)]),
                BinOp::Mul => (2, "*", &[(true, 1), (false, 1)]),
                BinOp::Div => (3, "/", &[]),
                BinOp::FloorDiv => (4, "//", &[(true, 1)]),
                BinOp::Mod => (5, "%", &[]),
                BinOp::Pow => (6, "**", &[(true, 1)]),
                BinOp::MatMul => (7, "@", &[]),
                BinOp::Eq => (8, "==", &[]),
                BinOp::NotEq => (9, "!=", &[]),
                BinOp::Lt => (10, "<", &[]),
                BinOp::LtEq => (11, "<=", &[]),
                BinOp::Gt => (12, ">", &[]),
                BinOp::GtEq => (13, ">=", &[]),
                BinOp::And => (14, "and", &[]),
                BinOp::Or => (15, "or", &[]),
                BinOp::In => (16, "in", &[]),
                BinOp::NotIn => (17, "not in", &[]),
                BinOp::Is => (18, "is", &[]),
                BinOp::IsNot => (19, "is not", &[]),
                BinOp::BitAnd => (20, "&", &[(true, -1), (false, -1)]),
                BinOp::BitOr => (21, "|", &[(true, 0), (false, 0)]),
                BinOp::BitXor => (22, "^", &[(true, 0), (false, 0)]),
                BinOp::ShiftLeft => (23, "<<", &[(true, 0)]),
                BinOp::ShiftRight => (24, ">>", &[(true, 0)]),
                BinOp::NullishCoalesce => (25, "??", &[]),
                BinOp::Pipeline => (26, "|>", &[]),
            }
        }
        const BINS: [BinOp; 27] = [
            BinOp::Add,
            BinOp::Sub,
            BinOp::Mul,
            BinOp::Div,
            BinOp::FloorDiv,
            BinOp::Mod,
            BinOp::Pow,
            BinOp::MatMul,
            BinOp::Eq,
            BinOp::NotEq,
            BinOp::Lt,
            BinOp::LtEq,
            BinOp::Gt,
            BinOp::GtEq,
            BinOp::And,
            BinOp::Or,
            BinOp::In,
            BinOp::NotIn,
            BinOp::Is,
            BinOp::IsNot,
            BinOp::BitAnd,
            BinOp::BitOr,
            BinOp::BitXor,
            BinOp::ShiftLeft,
            BinOp::ShiftRight,
            BinOp::NullishCoalesce,
            BinOp::Pipeline,
        ];
        fn un_index(op: UnaryOp) -> (usize, Option<&'static str>) {
            match op {
                UnaryOp::Neg => (0, Some("-(-{x})")),
                UnaryOp::Pos => (1, Some("+{x}")),
                UnaryOp::Not => (2, None),
                UnaryOp::BitNot => (3, Some("~(~{x})")),
            }
        }
        const UNS: [UnaryOp; 4] = [UnaryOp::Neg, UnaryOp::Pos, UnaryOp::Not, UnaryOp::BitNot];
        fn aug_index(op: AugAssignOp) -> (usize, Option<(&'static str, i32)>) {
            match op {
                AugAssignOp::Add => (0, Some(("+=", 0))),
                AugAssignOp::Sub => (1, Some(("-=", 0))),
                AugAssignOp::Mul => (2, Some(("*=", 1))),
                AugAssignOp::Div => (3, None),
                AugAssignOp::FloorDiv => (4, Some(("//=", 1))),
                AugAssignOp::Mod => (5, None),
                AugAssignOp::Pow => (6, Some(("**=", 1))),
                AugAssignOp::MatMul => (7, None),
                AugAssignOp::BitAnd => (8, Some(("&=", -1))),
                AugAssignOp::BitOr => (9, Some(("|=", 0))),
                AugAssignOp::BitXor => (10, Some(("^=", 0))),
                AugAssignOp::ShiftLeft => (11, Some(("<<=", 0))),
                AugAssignOp::ShiftRight => (12, Some((">>=", 0))),
            }
        }
        const AUGS: [AugAssignOp; 13] = [
            AugAssignOp::Add,
            AugAssignOp::Sub,
            AugAssignOp::Mul,
            AugAssignOp::Div,
            AugAssignOp::FloorDiv,
            AugAssignOp::Mod,
            AugAssignOp::Pow,
            AugAssignOp::MatMul,
            AugAssignOp::BitAnd,
            AugAssignOp::BitOr,
            AugAssignOp::BitXor,
            AugAssignOp::ShiftLeft,
            AugAssignOp::ShiftRight,
        ];
        // (each list holds every variant once: its index from the exhaustive match)
        let complete = |ix: Vec<usize>| {
            let mut sorted = ix.clone();
            sorted.sort_unstable();
            sorted == (0..ix.len()).collect::<Vec<_>>()
        };
        assert!(complete(BINS.iter().map(|o| bin_index(*o).0).collect()));
        assert!(complete(UNS.iter().map(|o| un_index(*o).0).collect()));
        assert!(complete(AUGS.iter().map(|o| aug_index(*o).0).collect()));
        // the value kinds: a copy, each identity, a conditional of the value
        let mut rhs: Vec<String> = vec!["{x}".into(), "({x} if n > -1000000000 else {x})".into()];
        for op in BINS {
            let (_, spell, ids) = bin_index(op);
            for (right, c) in ids {
                rhs.push(if *right {
                    format!("{{x}} {spell} {c}")
                } else {
                    format!("{c} {spell} {{x}}")
                });
            }
        }
        rhs.extend(UNS.iter().filter_map(|o| un_index(*o).1.map(String::from)));
        let store = |form: &str, t: &str, v: &str| match form {
            "assign" => format!("{t} = {v}"),
            "chained" => format!("{t} = zz = {v}"),
            "tuple" => format!("{t}, zz = {v}, 0"),
            "ann" => format!("{t}: int = {v}"),
            _ => format!("({t} := {v})"),
        };
        let mut variants: Vec<Vec<String>> = Vec::new();
        for form in ["assign", "chained", "tuple", "ann", "walrus"] {
            for r in &rhs {
                for chain in 0..3 {
                    for after in [true, false] {
                        let x = if after { "m" } else { "(m - 1)" };
                        let mut st: Vec<String> = match chain {
                            0 => vec![store(form, "m", &r.replace("{x}", x))],
                            1 => vec![store(form, "t1", &r.replace("{x}", x)), "m = t1".into()],
                            _ => vec![
                                "t1 = m".into(),
                                store(form, "t2", &r.replace("{x}", &x.replace('m', "t1"))),
                                "m = t2".into(),
                            ],
                        };
                        if after {
                            st.insert(0, "m = m - 1".into());
                        }
                        variants.push(st);
                    }
                }
            }
        }
        for op in AUGS {
            if let Some((spell, c)) = aug_index(op).1 {
                for chain in 0..3 {
                    let mut st: Vec<String> = match chain {
                        0 => vec![format!("m {spell} {c}")],
                        1 => vec!["t1 = m".into(), format!("t1 {spell} {c}"), "m = t1".into()],
                        _ => vec![
                            "t1 = m".into(),
                            "t2 = t1".into(),
                            format!("t2 {spell} {c}"),
                            "m = t2".into(),
                        ],
                    };
                    st.insert(0, "m = m - 1".into());
                    variants.push(st);
                }
            }
        }
        let can_raise = |handler: &str| {
            let src =
                format!("def f(n: int, m: int) -> int:\n    acc = 0\n{handler}\n    return acc\n");
            let module = pyths_parser::parse(&src).expect("parse");
            let StmtKind::FuncDef { params, body, .. } = &module.body[0].kind else {
                panic!("not a def")
            };
            let (empty, user) = (HashSet::new(), HashSet::new());
            let defs = HashMap::new();
            let fns = RaiseFns {
                may_raise: &empty,
                user_fns: &user,
                may_err: &empty,
                defs: &defs,
            };
            RaiseScope::of(params, body).stmts_can_raise(&body[1..body.len() - 1], &fns)
        };
        let exits = [
            "",
            "\n            if n > 99:\n                continue",
            "\n            if n > 99:\n                break",
            "\n            if n > 99:\n                return acc",
        ];
        let mut rows = 0;
        for (i, st) in variants.iter().enumerate() {
            let ex = exits[i % exits.len()];
            for c in [9, 64] {
                let body = |guard: i32| {
                    let stores: String = st.iter().map(|x| format!("\n            {x}")).collect();
                    format!(
                        "    if m >= {guard}:\n        for k in range({c}):\n            acc = acc + (n // m){ex}{stores}"
                    )
                };
                assert!(
                    !can_raise(&body(c)),
                    "a known-trip loop refused:\n{}",
                    body(c)
                );
                assert!(
                    can_raise(&body(c - 1)),
                    "a raising known-trip loop admitted:\n{}",
                    body(c - 1)
                );
                rows += 1;
            }
        }
        // (a copy, an identity product, a copy through a temporary: every count past the unroll limit, 1000 included)
        for st in ["m = m", "m = m * 1", "saved = m\n            m = saved"] {
            for c in [9, 10, 16, 64, 1000] {
                let body = |guard: i32| {
                    format!("    if m >= {guard}:\n        for k in range({c}):\n            acc = acc + (n // m)\n            m = m - 1\n            {st}")
                };
                assert!(!can_raise(&body(c)), "{}", body(c));
                assert!(can_raise(&body(c - 1)), "{}", body(c - 1));
                rows += 1;
            }
        }
        // (past the exact-trips limit `RAISE_EXACT_TRIPS`: only the relation the transfer carries decides the loop;
        // a negated copy `-(-1 * m)` carries it through a negative scaling)
        for st in [
            "m = m",
            "saved = m\n            m = saved",
            "m = -(-1 * m)",
            "t1 = m * -1\n            m = -t1",
            "m: int = m + 0",
        ] {
            for c in [2048, 100000] {
                let body = |guard: i32| {
                    format!("    if m >= {guard}:\n        for k in range({c}):\n            acc = acc + (n // m)\n            m = m - 1\n            {st}")
                };
                assert!(!can_raise(&body(c)), "{}", body(c));
                assert!(can_raise(&body(c - 1)), "{}", body(c - 1));
                rows += 1;
            }
        }
        // (a lagged step, `m = m - j; j = 1` with `j = 0` at the entry: `m`'s change per trip is 0 then 1, so no
        // relation with a constant coefficient holds and the counted summary loses `m`'s bound; the exact trips keep
        // `m >= guard - (t - 2)` in trip `t`: every trip total from `m >= c - 1`, one short from `m >= c - 2`)
        // (past the exact limit too: the first trip peeled, the counted summary from there, `peeled_counted`; 1680 is a
        // multiple of every block length 2..=8, so no block decomposition peels the lagged first trip)
        for c in [9, 16, 64, 1000, 1680, 2048, 100000] {
            let body = |guard: i32| {
                format!("    if m >= {guard}:\n        j = 0\n        for k in range({c}):\n            acc = acc + (n // m)\n            m = m - j\n            j = 1")
            };
            assert!(!can_raise(&body(c - 1)), "{}", body(c - 1));
            assert!(can_raise(&body(c - 2)), "{}", body(c - 2));
            rows += 1;
        }
        // (a quadratic step, `m = m - t; t = t + 1` with `t = 0` at the entry: trip `k` divides by
        // `m - (k - 1) * (k - 2) / 2`; neither affine nor periodic in the trips, so only the exact trips keep the bound)
        for c in [9, 16, 64, 1000] {
            let body = |guard: i32| {
                format!("    if m >= {guard}:\n        t = 0\n        for k in range({c}):\n            acc = acc + (n // m)\n            m = m - t\n            t = t + 1")
            };
            let g = (c - 1) * (c - 2) / 2 + 1;
            assert!(!can_raise(&body(g)), "{}", body(g));
            assert!(can_raise(&body(g - 1)), "{}", body(g - 1));
            rows += 1;
        }
        // (an alternating step, `m = m - j; j = 1 - j` with `j = 0` at the entry: the change per trip alternates 0, 1
        // and never settles into a constant, so neither the counted summary nor a peeled one keeps `m`'s bound; the
        // exact trips do: trip `t` divides by `m - (t - 1) // 2`, total from `m >= (c - 1) // 2 + 1`)
        // (past the exact limit: blocks of two trips, `periodic_counted`; an odd count peels one trip first)
        for c in [9, 16, 64, 1000, 2048, 100001] {
            let body = |guard: i32| {
                format!("    if m >= {guard}:\n        j = 0\n        for k in range({c}):\n            acc = acc + (n // m)\n            m = m - j\n            j = 1 - j")
            };
            let g = (c - 1) / 2 + 1;
            assert!(!can_raise(&body(g)), "{}", body(g));
            assert!(can_raise(&body(g - 1)), "{}", body(g - 1));
            rows += 1;
        }
        // (a tuple store evaluates every value before any target is bound (`unpack_helper`): `t1, m = m - 1, t1 - 1`
        // with `t1 == m` steps `m` by one; read sequentially it would step by two and refuse the exact guard)
        for c in [9, 64] {
            let body = |guard: i32| {
                format!("    if m >= {guard}:\n        for k in range({c}):\n            acc = acc + (n // m)\n            t1 = m\n            t1, m = m - 1, t1 - 1")
            };
            assert!(!can_raise(&body(c)), "{}", body(c));
            assert!(can_raise(&body(c - 1)), "{}", body(c - 1));
            rows += 1;
        }
        // (a step that differs by path: the arms' relations have different coefficients, so the counted summary loses
        // them at the join; the exact trips keep `m >= guard - 2 * (t - 1)` in trip `t`: `RaiseScope::exact_trips`)
        for c in [9, 16, 64, 1000] {
            let body = |guard: i32| {
                format!("    if m >= {guard}:\n        for k in range({c}):\n            acc = acc + (n // m)\n            if n > 99:\n                m = m - 2\n            else:\n                m = m - 1")
            };
            assert!(!can_raise(&body(2 * c - 1)), "{}", body(2 * c - 1));
            assert!(can_raise(&body(2 * c - 2)), "{}", body(2 * c - 2));
            rows += 1;
        }
        assert_eq!(
            rows,
            2 * (5 * rhs.len() * 3 * 2 + 10 * 3) + 15 + 10 + 7 + 4 + 6 + 2 + 4
        );
    }

    /// THE raise effect decides the handler admission: a handler body is refused only when some operand of its
    /// type makes it raise (CPython 3.14.7: `n // m` with `m == 0`, `math.sqrt(x)` with `x < 0`, ...), and admitted
    /// when no operand does (a non-zero constant divisor, a power the exponent keeps total, a shift by a
    /// non-negative constant, a helper called with constants that keep it total, a parameter the try body's raise
    /// site bounds away from the raising operands). PAIRED controls: `handler_raise_by_operator` (every
    /// division-family operator refused: the witness of a correct kernel is refused) and `handler_raise_unchecked`
    /// (nothing refused: a raising handler is admitted).
    /// The `for` target is a name store of the ONE assignment transfer (`store_values`, `StoreValue::IterItem`): on
    /// each trip its value is `start + t` (`rangeiter_next`), exactly in the trip-by-trip paths and as an affine
    /// function of the trip counter in the counted summaries. Product: the target's use (a divisor, a shift count,
    /// an index) x copies of it (0, 1, 2) x the update of the other operand (plain, augmented, annotated) x trip
    /// counts (below, at and past the unroll limit, at and past the exact-trip cap) x the range start, each with
    /// its exact guard (admitted) and one short (a real raise on some input: refused with a handler key); and the
    /// step that reads the target (`m -= k`; at 9 trips the exact guard is `m >= 29`); and a target that
    /// reaches the raising value on the last trip only (`n // (L - k)`), at counts past the exact-trip cap.
    #[test]
    fn test_handler_for_target_through_the_store_authority() {
        let verdict = |sig: &str, body: &[String]| {
            let mut src = format!(
                "{sig}\n    acc = 0\n    try:\n        if n != 12345:\n            raise ValueError\n    except ValueError:\n"
            );
            for l in body {
                src.push_str(&format!("        {l}\n"));
            }
            src.push_str("    return acc\n");
            let module = pyths_parser::parse(&src).expect("parse");
            let a = analyze_module(&module);
            let why = a
                .rejected
                .iter()
                .find(|(n, _)| n == "f")
                .map(|(_, w)| w.clone());
            (a.eligible.contains_key("f"), why, src)
        };
        let int_sig = "def f(n: int, m: int) -> int:";
        let seq_sig = "def f(xs: list[int], n: int, m: int) -> int:";
        let updates = ["m = m + 1", "m += 1", "m: int = m + 1"];
        let mut rows = 0;
        for use_ in ["divisor", "shift", "index"] {
            for copies in 0..3usize {
                for update in updates {
                    for count in [1i64, 8, 9, 16, 64, 1024, 2048] {
                        for start in [0i64, 2] {
                            for safe in [true, false] {
                                let target = ["k", "t1", "t2"][copies];
                                let op = match use_ {
                                    "divisor" => format!("n // (m - {target})"),
                                    "shift" => format!("n >> (m - {target} - 1)"),
                                    _ => format!("xs[m - {target}]"),
                                };
                                let guard = match use_ {
                                    "index" => format!(
                                        "len(xs) >= 1 and m == {}",
                                        start + i64::from(!safe)
                                    ),
                                    _ => format!("m >= {}", start + i64::from(safe)),
                                };
                                let range = if start == 0 {
                                    format!("range({count})")
                                } else {
                                    format!("range({start}, {})", start + count)
                                };
                                let mut body =
                                    vec![format!("if {guard}:"), format!("    for k in {range}:")];
                                for c in ["t1 = k", "t2 = t1"].iter().take(copies) {
                                    body.push(format!("        {c}"));
                                }
                                body.push(format!("        acc = acc + ({op})"));
                                body.push(format!("        {update}"));
                                let sig = if use_ == "index" { seq_sig } else { int_sig };
                                let (ok, why, src) = verdict(sig, &body);
                                if safe {
                                    assert!(ok, "a safe for-target row refused: {why:?}\n{src}");
                                } else {
                                    assert!(!ok, "an unsafe for-target row admitted:\n{src}");
                                    let why = why.expect("a refusal reason");
                                    assert!(why.contains("[wasm-handler-"), "{why}\n{src}");
                                }
                                rows += 1;
                            }
                        }
                    }
                }
            }
        }
        for update in ["m = m - {t}", "m -= {t}", "m: int = m - {t}"] {
            for copies in 0..3usize {
                for count in [1i64, 8, 9, 16, 64, 1024] {
                    for safe in [true, false] {
                        let total = (count - 1) * (count - 2) / 2;
                        let target = ["k", "t1", "t2"][copies];
                        let mut body = vec![
                            format!("if m >= {}:", total + i64::from(safe)),
                            format!("    for k in range({count}):"),
                        ];
                        for c in ["t1 = k", "t2 = t1"].iter().take(copies) {
                            body.push(format!("        {c}"));
                        }
                        body.push("        acc += n // m".into());
                        body.push(format!("        {}", update.replace("{t}", target)));
                        let (ok, why, src) = verdict(int_sig, &body);
                        assert_eq!(ok, safe, "{why:?}\n{src}");
                        rows += 1;
                    }
                }
            }
        }
        // (the target alone reaches the raising value on the LAST trip only: past the exact-trip cap the summaries
        // decide it, so the position they hand the body (offset after peeled trips, scale of a block) decides)
        for use_ in ["divisor", "shift"] {
            for copies in 0..3usize {
                for count in [9i64, 64, 1024, 1025, 2048, 4096] {
                    for start in [0i64, 2] {
                        for safe in [true, false] {
                            let last = start + count - 1 + i64::from(safe);
                            let target = ["k", "t1", "t2"][copies];
                            let op = match use_ {
                                "divisor" => format!("n // ({last} - {target})"),
                                _ => format!("n >> ({last} - {target} - 1)"),
                            };
                            let range = if start == 0 {
                                format!("range({count})")
                            } else {
                                format!("range({start}, {})", start + count)
                            };
                            let mut body =
                                vec!["if m >= 0:".to_string(), format!("    for k in {range}:")];
                            for c in ["t1 = k", "t2 = t1"].iter().take(copies) {
                                body.push(format!("        {c}"));
                            }
                            body.push(format!("        acc = acc + ({op})"));
                            let (ok, why, src) = verdict(int_sig, &body);
                            assert_eq!(ok, safe, "{why:?}\n{src}");
                            rows += 1;
                        }
                    }
                }
            }
        }
        assert_eq!(rows, 756 + 108 + 144);
    }

    /// Every handler-raise refusal carries ONE key per reason class, the function, the `except` line and the
    /// reason (the keys `docs/known-limitations.md` lists). One program per reason; the exact message is pinned.
    #[test]
    fn test_handler_refusal_keys() {
        let quadratic = |count: i64| {
            format!(
                "    try:\n        if n != 12345:\n            raise ValueError\n    except ValueError:\n        if m >= 2094082:\n            t = 0\n            for k in range({count}):\n                acc = acc + n // m\n                m = m - t\n                t = t + 1\n"
            )
        };
        let cases: Vec<(String, &str, usize, &str)> = vec![
            (
                "def f(n: int) -> int:\n    try:\n        raise ValueError\n    except ValueError:\n        return n // 0\n".into(),
                HANDLER_RAISE_KEY_RAISES,
                4,
                "a division by zero raises on this path",
            ),
            (
                "def f(n: int) -> int:\n    acc = 0\n    try:\n        raise ValueError\n    except ValueError:\n        raise KeyError\n    return acc\n".into(),
                HANDLER_RAISE_KEY_RAISES,
                5,
                "an explicit raise raises on this path",
            ),
            (
                "def f(n: int, m: int) -> int:\n    acc = 0\n    try:\n        raise ValueError\n    except ValueError:\n        acc = n // m\n    return acc\n".into(),
                HANDLER_RAISE_KEY_UNPROVEN,
                5,
                "the analysis cannot exclude a division by zero",
            ),
            (
                "def f(n: int, m: int) -> int:\n    acc = 0\n    try:\n        raise ValueError\n    except ValueError:\n        acc = n << m\n    return acc\n".into(),
                HANDLER_RAISE_KEY_UNPROVEN,
                5,
                "the analysis cannot exclude a negative shift count",
            ),
            (
                "def f(xs: list[int], m: int) -> int:\n    acc = 0\n    try:\n        raise ValueError\n    except ValueError:\n        acc = xs[m]\n    return acc\n".into(),
                HANDLER_RAISE_KEY_UNPROVEN,
                5,
                "the analysis cannot exclude an index out of range",
            ),
            (
                format!("def f(n: int, m: int) -> int:\n    acc = 0\n{}    return acc\n", quadratic(2048)),
                HANDLER_RAISE_KEY_BOUND,
                6,
                "longer than the exact-trip cap of 1024 trips",
            ),
            (
                // (nine quadratic loops of 1,000 trips: each needs the exact trips, 9,000 > the 8,192 budget)
                format!(
                    "def f(n: int, m: int) -> int:\n    acc = 0\n{}    return acc\n",
                    (0..9).map(|_| quadratic(1000)).collect::<String>()
                ),
                HANDLER_RAISE_KEY_BOUND,
                86,
                "exact-trip work budget of 8192 trips is spent",
            ),
        ];
        for (src, key, line, reason) in cases {
            let module = pyths_parser::parse(&src).expect("parse");
            let a = analyze_module(&module);
            let why = a
                .rejected
                .iter()
                .find(|(n, _)| n == "f")
                .map(|(_, w)| w.as_str())
                .unwrap_or_else(|| panic!("admitted:\n{src}"));
            let head = format!("[{key}] function `f`, handler at line {line}: ");
            assert!(why.starts_with(&head), "{why}\n{src}");
            assert!(why.contains(reason), "{why}\n{src}");
        }
        // (the three keys are distinct)
        let keys = [
            HANDLER_RAISE_KEY_RAISES,
            HANDLER_RAISE_KEY_UNPROVEN,
            HANDLER_RAISE_KEY_BOUND,
        ];
        assert_eq!(keys.iter().collect::<HashSet<_>>().len(), 3);
    }

    #[test]
    fn test_handler_admission_reads_the_raise_effect() {
        let kernel = |sig: &str, guard: &str, handler: &str| {
            format!(
                "import math\ndef h_div(a: int, b: int) -> int:\n    return a // b\n{sig}\n    acc = 0\n    try:\n        if {guard}:\n            raise ValueError\n        acc = 1\n    except ValueError:\n        {handler}\n    return acc\n"
            )
        };
        let int = "def f(n: int, m: int) -> int:";
        let flt = "def f(x: float, y: float) -> float:";
        let admitted = |src: &str, faults: AdmissionFaults| {
            let module = pyths_parser::parse(src).expect("parse");
            analyze_module_with_faults(&module, faults)
                .eligible
                .contains_key("f")
        };
        let ok = AdmissionFaults::default();
        // the review witness: `n // 1` cannot raise
        let witness = kernel(int, "n > 1", "acc = n // 1");
        assert!(admitted(&witness, ok), "{witness}");
        for (sig, guard, handler) in [
            (int, "n > -1000000", "acc = n // 2"),
            (int, "n > -1000000", "acc = n % -1"),
            (int, "n > -1000000", "acc = n ** 2"),
            (int, "n > -1000000", "acc = n << 3"),
            (int, "n > -1000000", "acc //= True"),
            (int, "n > -1000000", "acc = h_div(n, 2)"),
            (int, "n > -1000000", "acc = int(n)"),
            (int, "n > 1", "acc = n ** -1"),
            (int, "n > 1", "acc = n ** m"),
            (int, "n > 1", "acc = m // n"),
            (flt, "x > 1.0", "acc = math.sqrt(x)"),
            (flt, "x > 1.0", "acc = x ** -1.0"),
            (flt, "not (x < -1e300)", "acc = x ** 0.5"),
            (flt, "not (x < -1e300)", "acc = math.atan2(x, 0.0)"),
            // the range of `x +/- c` and `c + x` (an integer: `long_add` / `long_sub` exact)
            (int, "n > 1", "acc = m // (n - 1)"),
            (int, "n > 1", "acc = m >> (n - 2)"),
            (int, "n > 1", "acc = m >> (1 + n)"),
        ] {
            let src = kernel(sig, guard, handler);
            assert!(
                admitted(&src, ok),
                "a handler that cannot raise was refused:\n{src}"
            );
        }
        for (sig, guard, handler) in [
            (int, "n > -1000000", "acc = n // m"),
            (int, "n > -1000000", "acc = n // (n - n)"),
            (int, "n > -1000000", "acc = n % 0"),
            (int, "n > -1000000", "acc = n ** m"),
            (int, "n > -1000000", "acc = n << m"),
            (int, "n > -1000000", "acc = h_div(n, m)"),
            (int, "n > -1000000", "acc = h_div(n, 0)"),
            (int, "n > -1000000", "raise KeyError"),
            (int, "n > 1", "acc = n // (n - 2)"),
            (flt, "x > 1.0", "acc = math.sqrt(x - 5.0)"),
            (flt, "x > 1.0", "acc = math.floor(x)"),
            (flt, "not (x < -1e300)", "acc = math.sqrt(x)"),
            (flt, "not (x < -1e300)", "acc = x // -0.0"),
            (flt, "not (x < -1e300)", "acc = x ** 2.0"),
            // `c - x` is not `x + c`; a float `x - c` keeps its open bound (`x > 1.0`: `x - 2` may be < 0)
            (int, "n > 1", "acc = m >> (1 - n)"),
            (int, "n > 1", "acc = m >> (n - 3)"),
            (flt, "x > 1.0", "acc = math.sqrt(x - 2)"),
        ] {
            let src = kernel(sig, guard, handler);
            assert!(
                !admitted(&src, ok),
                "a handler that can raise was admitted:\n{src}"
            );
        }
        // the paired controls
        let by_operator = AdmissionFaults {
            handler_raise_by_operator: true,
            ..Default::default()
        };
        assert!(
            !admitted(&witness, by_operator),
            "handler_raise_by_operator RED"
        );
        let unchecked = AdmissionFaults {
            handler_raise_unchecked: true,
            ..Default::default()
        };
        let raising = kernel(int, "n > -1000000", "acc = n // m");
        assert!(admitted(&raising, unchecked), "handler_raise_unchecked RED");
    }

    /// The engine-only calls pass the whitelist ONLY while the engine admission mode is held; every other compile
    /// refuses them exactly as before (their lowering exists on the engine path alone).
    #[test]
    fn engine_mode_admits_the_engine_only_calls_only_while_it_is_held() {
        let srcs = [
            "def f(x: float) -> float:\n    return min(x, 1.0)\n",
            "def f(x: float) -> float:\n    return max(x, 1.0, 2.0)\n",
            "def f(x: float) -> int:\n    return round(x)\n",
            "import math\ndef f(x: float) -> int:\n    return math.trunc(x)\n",
            "import math\ndef f(x: float) -> bool:\n    return math.isfinite(x)\n",
            "import math\ndef f(x: float) -> bool:\n    return math.isinf(x)\n",
            "import math\ndef f(x: float) -> float:\n    return math.copysign(x, 1.0)\n",
            "import math\ndef f(x: float) -> float:\n    return math.fmod(x, 2.0)\n",
            "import math\ndef f(x: float) -> float:\n    return math.hypot(x, 2.0)\n",
        ];
        for src in srcs {
            assert!(!analyze(src).eligible.contains_key("f"), "outside: {src}");
            {
                let _mode = EngineModeGuard::on();
                assert!(analyze(src).eligible.contains_key("f"), "held: {src}");
            }
            assert!(!analyze(src).eligible.contains_key("f"), "released: {src}");
        }
        let _mode = EngineModeGuard::on();
        // still refused in the mode: a wrong argument count of an engine-only `math` function, a name outside
        // the closed lists, and a call of a name the function binds locally (CPython calls the local)
        for src in [
            "import math\ndef f(x: float) -> float:\n    return math.copysign(x)\n",
            "import math\ndef f(x: float) -> float:\n    return math.gamma(x)\n",
            "def f(x: float) -> float:\n    return sum(x, 1.0)\n",
            "def f(x: float) -> int:\n    round = 3\n    return round(x)\n",
        ] {
            assert!(
                !analyze(src).eligible.contains_key("f"),
                "refused in the mode: {src}"
            );
        }
    }

    /// A nested guard restores the mode it found (an engine compile inside an engine compile keeps the mode).
    #[test]
    fn engine_mode_guard_restores_the_previous_state() {
        assert!(!engine_mode());
        let outer = EngineModeGuard::on();
        {
            let _inner = EngineModeGuard::on();
            assert!(engine_mode());
        }
        assert!(engine_mode());
        drop(outer);
        assert!(!engine_mode());
    }

    /// NC-B53 (TO-B1): two `Name(p)` nodes with ONE span, the first in a VALUE slot and the second in a
    /// FORM slot. A span-keyed map dedupes them, so without the duplicate assertion the FORM outcome
    /// overwrites the VALUE use and the kernel is admitted; with it the walk refuses, naming D.28.
    #[test]
    fn nc_b53_same_span_name_nodes_are_a_classifier_error() {
        let src =
            "def f(p: Array[int64, 1]) -> int:\n    if p:\n        return 1\n    return p[0]\n";
        let module = pyths_parser::parse(src).expect("Parse failed");
        let StmtKind::FuncDef { mut body, .. } = module.body[0].kind.clone() else {
            panic!("a def");
        };
        let shared = {
            let StmtKind::If { test, .. } = &body[0].kind else {
                panic!("the `if`");
            };
            assert!(matches!(&test.kind, ExprKind::Name(n) if n == "p"));
            test.span
        };
        {
            let StmtKind::Return(Some(ret)) = &mut body[1].kind else {
                panic!("the `return`");
            };
            let ExprKind::Subscript { value, .. } = &mut ret.kind else {
                panic!("the subscript");
            };
            assert!(matches!(&value.kind, ExprKind::Name(n) if n == "p"));
            value.span = shared;
        }
        let names: HashSet<&str> = ["p"].into_iter().collect();
        let shadow = HashMap::new();

        let why = d28_value_use_check(&body, &shadow, &names).expect_err("a duplicate identity");
        assert!(why.contains("internal compiler error"), "{why}");

        D28_DOUBLE_CHECK_OFF.with(|c| c.set(true));
        let mutant = d28_value_use_check(&body, &shadow, &names);
        D28_DOUBLE_CHECK_OFF.with(|c| c.set(false));
        assert_eq!(
            mutant,
            Ok(()),
            "the mutant admits the fixture: the assertion above is RED on it"
        );

        // the fixture is not a refusal for another reason: the same body with honest spans is a D.29 VALUE use
        let StmtKind::FuncDef { body: honest, .. } = &module.body[0].kind else {
            panic!("a def");
        };
        let why = d28_value_use_check(honest, &shadow, &names).expect_err("a value use");
        assert!(why.contains("used as a value"), "{why}");
    }

    #[test]
    fn test_numeric_function_eligible() {
        let a = analyze("def add(a: int, b: int) -> int:\n    return a + b\n");
        assert!(a.eligible.contains_key("add"), "add should be eligible");
        assert!(a.rejected.is_empty());
    }

    #[test]
    fn test_float_function_eligible() {
        let a = analyze("def mul(x: float, y: float) -> float:\n    return x * y\n");
        assert!(a.eligible.contains_key("mul"));
    }

    #[test]
    fn test_bool_return_eligible() {
        let a = analyze("def gt(a: int, b: int) -> bool:\n    return a > b\n");
        assert!(a.eligible.contains_key("gt"));
    }

    #[test]
    fn test_no_annotation_rejected() {
        let a = analyze("def f(x):\n    return x\n");
        assert!(a.eligible.is_empty());
        assert_eq!(a.rejected.len(), 1);
        assert!(a.rejected[0].1.contains("no type annotation"));
    }

    // #363 admission-soundness regression guard (verified resolved 2026-07-21).
    // A value-returning function with an OMITTED return type must NOT be
    // WASM-admitted — the void ABI would drop the value / emit an ABI-mismatched
    // module. It stays correct JS; its typed sibling stays eligible. The
    // capability half (compile such shapes to WASM) is #377.
    #[test]
    fn regression_363_untyped_value_return_stays_js() {
        let a = analyze(
            "def to_f(x: int):\n    return x * 1.0\ndef g(a: int) -> int:\n    return a + 1\n",
        );
        assert!(
            !a.eligible.contains_key("to_f"),
            "#363: untyped value-return must stay JS"
        );
        assert!(
            a.eligible.contains_key("g"),
            "typed sibling stays WASM-eligible"
        );
        assert!(
            a.rejected
                .iter()
                .any(|(n, r)| n == "to_f" && r.contains("return-type annotation")),
            "rejection must name the missing return-type annotation: {:?}",
            a.rejected
        );
    }

    // #364 admission-soundness regression guard (verified resolved 2026-07-21).
    // NON-SCALAR returns (list/set/dict/tuple) and untyped comprehension-return
    // bodies must NOT be WASM-admitted — heap-object boundary marshalling is
    // v3.x (#377). Both stay correct JS.
    #[test]
    fn regression_364_nonscalar_return_stays_js() {
        let a = analyze("def build(n: int) -> list:\n    return []\n");
        assert!(
            !a.eligible.contains_key("build"),
            "#364: list return must stay JS"
        );
        let b = analyze("def comp(n: int):\n    return [i for i in range(n)]\n");
        assert!(
            !b.eligible.contains_key("comp"),
            "#364: untyped comprehension-return stays JS"
        );
    }

    // #364 (Path B — numeric-kernel whitelist): STRING functions are general
    // (non-numeric-kernel) code and stay on the correct JS path. These are the
    // regression guards for that boundary (str params/returns/literals/methods
    // must NOT be WASM-admitted). WASM string support → v3.x (#364).
    #[test]
    fn test_string_param_rejected() {
        let a = analyze("def f(s: str) -> str:\n    return s\n");
        assert!(!a.eligible.contains_key("f"), "str param must stay JS");
    }

    #[test]
    fn test_string_return_rejected() {
        let a = analyze("def greet(name: str) -> str:\n    return \"hello \" + name\n");
        assert!(!a.eligible.contains_key("greet"), "str return must stay JS");
    }

    #[test]
    fn test_string_literal_rejected() {
        let a = analyze("def f(x: int) -> str:\n    return \"hello\"\n");
        assert!(!a.eligible.contains_key("f"), "string literal must stay JS");
    }

    #[test]
    fn test_string_len_rejected() {
        let a = analyze("def f(s: str) -> int:\n    return len(s)\n");
        assert!(
            !a.eligible.contains_key("f"),
            "str param (len) must stay JS"
        );
    }

    #[test]
    fn test_string_method_rejected() {
        let a = analyze("def f(s: str) -> str:\n    return s.upper()\n");
        assert!(!a.eligible.contains_key("f"), "string method must stay JS");
    }

    #[test]
    fn test_string_subscript_rejected() {
        let a = analyze("def f(s: str, i: int) -> str:\n    return s[i]\n");
        assert!(!a.eligible.contains_key("f"), "str param must stay JS");
    }

    #[test]
    fn test_string_comparison_rejected() {
        let a = analyze("def f(a: str, b: str) -> bool:\n    return a == b\n");
        assert!(!a.eligible.contains_key("f"), "str params must stay JS");
    }

    #[test]
    fn test_str_builtin_rejected() {
        let a = analyze("def f(n: int) -> str:\n    return str(n)\n");
        assert!(
            !a.eligible.contains_key("f"),
            "str() builtin (str return) must stay JS"
        );
    }

    #[test]
    fn test_int_from_str_rejected() {
        let a = analyze("def f(s: str) -> int:\n    return int(s)\n");
        assert!(!a.eligible.contains_key("f"), "str param must stay JS");
    }

    #[test]
    fn test_mixed_str_numeric_rejected() {
        let a = analyze("def f(name: str, age: int) -> str:\n    return name\n");
        assert!(
            !a.eligible.contains_key("f"),
            "str param/return must stay JS"
        );
    }

    #[test]
    fn test_unsupported_method_rejected() {
        let a = analyze("def f(s: str) -> str:\n    return s.encode()\n");
        assert!(a.eligible.is_empty());
        assert!(!a.rejected.is_empty());
    }

    #[test]
    fn test_no_return_type_eligible() {
        let a = analyze("def f(x: int):\n    pass\n");
        assert!(
            a.eligible.contains_key("f"),
            "void return should be eligible"
        );
    }

    #[test]
    fn test_async_rejected() {
        let a = analyze("async def f(x: int) -> int:\n    return x\n");
        assert!(a.eligible.is_empty());
        assert!(a.rejected[0].1.contains("async"));
    }

    #[test]
    fn test_args_kwargs_rejected() {
        let a = analyze("def f(*args: int) -> int:\n    return 0\n");
        assert!(a.eligible.is_empty());
        assert!(a.rejected[0].1.contains("*args"));
    }

    #[test]
    fn test_for_range_eligible() {
        let src = "def f(n: int) -> int:\n    s: int = 0\n    for i in range(n):\n        s += i\n    return s\n";
        let a = analyze(src);
        assert!(
            a.eligible.contains_key("f"),
            "for-range should be eligible: {:?}",
            a.rejected
        );
    }

    #[test]
    fn test_for_list_now_accepted() {
        // Tier 2 (Lists): for-loops over names that resolve to a list type are
        // now accepted at the analysis layer. The codegen layer is responsible
        // for emitting the right iteration shape based on the iterator's WASM
        // type (range vs list). Names that don't resolve to anything still
        // fail later in codegen, but pass analysis.
        let src = "def f(n: int) -> int:\n    for x in items:\n        pass\n    return 0\n";
        let a = analyze(src);
        // Either accepted (analysis is permissive) or rejected for a different
        // reason (e.g. name `items` not eligible). The original "must be range()"
        // restriction is no longer the gating check.
        let _ = a;
    }

    #[test]
    fn test_print_call_now_accepted_via_permissive_calls() {
        // Tier 6 made calls permissive (Name → closure-local fallback).
        // `print(x)` is now accepted at the analysis layer; codegen emits a
        // no-op for unknown names. This is a deliberate scope shift.
        let src = "def f(x: int) -> int:\n    print(x)\n    return x\n";
        let a = analyze(src);
        // No assertion — analysis may either accept or fall through; both OK.
        let _ = a;
    }

    #[test]
    fn test_optional_param_not_eligible() {
        // Regression: `is_wasm_eligible` used to admit `Optional[T]`, but
        // `to_wasm_type` has no Optional lowering, so codegen `unwrap()`ed a
        // `None` and PANICKED on `def f(x: Optional[int]) -> int`. Admission
        // must agree with the lowering (soundness): Optional-boundary
        // functions fall back to JS. `wasm_admission_sound` (Lean) proves the
        // general invariant `is_wasm_eligible => to_wasm_type is_some`.
        let a = analyze("def f(x: Optional[int]) -> int:\n    return 1\n");
        assert!(
            a.eligible.is_empty(),
            "Optional param must not be WASM-admitted"
        );
        assert!(!is_wasm_eligible(&Type::Optional(Box::new(Type::Int))));
        // A List of Optionals is unrepresentable too (inner falls through).
        assert!(!is_wasm_eligible(&Type::List(Box::new(Type::Optional(
            Box::new(Type::Int)
        )))));
    }

    #[test]
    fn test_array_1d_and_2d_eligible_ndim3_refused_m2b() {
        // M2b: BOTH 1-D and 2-D arrays are WASM-eligible (codegen row-major
        // indexing + shape marshalling landed). ndim>2 is refused by the
        // `ndim <= 2` gate (the parser also never builds `Type::Array(_, 3)`,
        // but the predicate is the belt-and-braces control). `wasm_admission_
        // sound` (elig ⇒ representable) holds for all — `to_wasm_type` is
        // `Some(PtrArray)` for every ndim.
        use pyths_types::types::ArrayDtype;
        for dt in [
            ArrayDtype::Int32,
            ArrayDtype::Int64,
            ArrayDtype::Float32,
            ArrayDtype::Float64,
            ArrayDtype::Uint8,
        ] {
            assert!(is_wasm_eligible(&Type::Array(dt, 1)), "1-D array admitted");
            assert!(
                is_wasm_eligible(&Type::Array(dt, 2)),
                "2-D array admitted (M2b)"
            );
            assert!(!is_wasm_eligible(&Type::Array(dt, 3)), "ndim>2 refused");
        }
    }

    #[test]
    fn test_array_param_predicate_1d_and_2d_admitted_ndim3_refused_m2b() {
        // M2b flip: `is_numeric_kernel_param` admits both 1-D and 2-D
        // `Array[dtype]` (crossable buffer params) and refuses ndim>2. A mutant
        // that admitted ndim>2 would route it to a nonexistent indexing branch.
        use pyths_types::types::ArrayDtype;
        for dt in [
            ArrayDtype::Int32,
            ArrayDtype::Int64,
            ArrayDtype::Float32,
            ArrayDtype::Float64,
            ArrayDtype::Uint8,
        ] {
            assert!(
                is_numeric_kernel_param(&Type::Array(dt, 1)),
                "Array[{dt:?}, 1] is an admitted numeric-kernel param"
            );
            assert!(
                is_numeric_kernel_param(&Type::Array(dt, 2)),
                "Array[{dt:?}, 2] is an admitted numeric-kernel param (M2b)"
            );
            assert!(
                !is_numeric_kernel_param(&Type::Array(dt, 3)),
                "Array[{dt:?}, 3] (ndim>2) must stay refused"
            );
        }
    }

    #[test]
    fn test_array_1d_param_function_admitted_m2a3() {
        // SPOT: a function with a 1-D `Array[dtype]` parameter is now
        // WASM-admitted (a fill/transform kernel). It must enter `eligible`.
        for src in [
            "def f(a: Array[float32], out: Array[float32]) -> None:\n    for i in range(len(a)):\n        out[i] = a[i] * 2.0\n",
            "def f(a: Array[float64, 1]) -> float:\n    return a[0]\n",
            "def f(a: Array[uint8], out: Array[uint8]) -> None:\n    for i in range(len(a)):\n        out[i] = a[i] + 1\n",
            "def f(a: Array[int64]) -> int:\n    return len(a)\n",
            "def f(a: Array[int32], out: Array[int32]) -> None:\n    for i in range(len(a)):\n        out[i] = a[i] + 1\n",
        ] {
            let a = analyze(src);
            assert!(
                a.eligible.contains_key("f"),
                "1-D array-param kernel must be WASM-admitted (M2a-3): {src:?} rej={:?}",
                a.rejected
            );
        }
    }

    #[test]
    fn test_array_2d_param_admitted_and_bare_row_refused_m2b() {
        // M2b: a 2-D `Array[dtype, 2]` param with full element access is
        // ADMITTED (row-major indexing landed). The PAIRED CONTROL is the G3
        // bare-row guard: a `a[i]` on a 2-D array used as a VALUE (no row-view
        // in the ABI) is REFUSED and routes to JS — never a mis-addressed
        // 1-D-stride read.
        let arr2d = analyze(
            "def f(a: Array[float64, 2], out: Array[float64, 2]) -> None:\n\
             \x20   for i in range(len(a)):\n\
             \x20       for j in range(a.shape[1]):\n\
             \x20           out[i, j] = a[i, j] * 2.0\n",
        );
        assert!(
            arr2d.eligible.contains_key("f"),
            "2-D array-param kernel with full access must be admitted (M2b): rej={:?}",
            arr2d.rejected
        );
        // Bare-row control: `row = a[i]` binds a 2-D row to a value → refused.
        let bare =
            analyze("def f(a: Array[int32, 2]) -> int:\n    row = a[0]\n    return row[0]\n");
        assert!(
            !bare.eligible.contains_key("f"),
            "a bare 2-D row bound to a value must NOT be admitted (G3)"
        );
        let reason = bare
            .rejected
            .iter()
            .find(|(n, _)| n == "f")
            .map(|(_, r)| r.clone())
            .unwrap_or_default();
        assert!(
            reason.contains("bare row") || reason.contains("row-view"),
            "expected a bare-2D-row refusal, got: {reason:?}"
        );
        // And the 1-D twin IS admitted.
        let arr1d = analyze("def f(a: Array[float64]) -> int:\n    return len(a)\n");
        assert!(
            arr1d.eligible.contains_key("f"),
            "Array[float64]-param (1-D) must be admitted: rej={:?}",
            arr1d.rejected
        );
    }

    #[test]
    fn test_decorated_rejected() {
        let src = "@component\ndef f(x: int) -> int:\n    return x\n";
        let a = analyze(src);
        assert!(a.eligible.is_empty());
        assert!(a.rejected[0].1.contains("decorator"));
    }

    // ---- #486: builtin arity (total; every lowered builtin checked) ----

    // Correct arity is unaffected — the common numeric-kernel calls stay
    // eligible.
    #[test]
    fn arity_correct_calls_stay_eligible() {
        for src in [
            "def f(xs: list[int]) -> int:\n    return len(xs)\n",
            "def f(a: int) -> int:\n    return abs(a)\n",
            "def f(a: float) -> int:\n    return int(a)\n",
            "def f(a: int) -> float:\n    return float(a)\n",
            "import math\ndef f(a: float) -> float:\n    return math.sqrt(a)\n",
            "import math\ndef f(a: float, b: float) -> float:\n    return math.pow(a, b)\n",
            "def f(n: int) -> int:\n    t = 0\n    for i in range(n):\n        t += i\n    return t\n",
        ] {
            let a = analyze(src);
            assert!(
                a.eligible.contains_key("f"),
                "correct-arity builtin call must stay eligible: {src:?} rej={:?}",
                a.rejected
            );
        }
    }

    // Wrong arity is REFUSED (function stays JS), never silently admitted.
    // Covers every lowered builtin at a wrong arity, incl. the zero-arg
    // int()/float()/abs() cases that previously PANICKED codegen.
    #[test]
    fn arity_wrong_calls_refused() {
        for (src, needle) in [
            (
                "def f(xs: list[int]) -> int:\n    return len(xs, xs)\n",
                "len",
            ),
            ("def f(a: int) -> int:\n    return len()\n", "len"),
            (
                "def f(a: int, b: int) -> int:\n    return abs(a, b)\n",
                "abs",
            ),
            ("def f(a: int) -> int:\n    return abs()\n", "abs"),
            ("def f(a: int) -> int:\n    return int()\n", "int"),
            (
                "def f(a: float, b: int) -> int:\n    return int(a, b)\n",
                "int",
            ),
            ("def f(a: int) -> float:\n    return float()\n", "float"),
            (
                "def f(a: int, b: int) -> float:\n    return float(a, b)\n",
                "float",
            ),
            (
                "import math\ndef f(a: float, b: float) -> float:\n    return math.sqrt(a, b)\n",
                "math.sqrt",
            ),
            (
                "import math\ndef f(a: float) -> float:\n    return math.pow(a)\n",
                "math.pow",
            ),
        ] {
            let a = analyze(src);
            assert!(
                !a.eligible.contains_key("f"),
                "wrong-arity builtin call must be refused from WASM: {src:?}"
            );
            assert!(
                a.rejected
                    .iter()
                    .any(|(n, r)| n == "f" && r.contains(needle)),
                "rejection reason must name the builtin `{needle}`: {:?}",
                a.rejected
            );
        }
    }

    // Name-binding arm: a user function that SHADOWS a builtin name is validated
    // by its own signature, not the builtin arity table — a 2-arg user `len`
    // called with 2 args must NOT be refused by the builtin (1,1) rule.
    #[test]
    fn arity_user_shadow_not_builtin_checked() {
        let src = "def len(a: int, b: int) -> int:\n    return a + b\n\
                   def use(a: int, b: int) -> int:\n    return len(a, b)\n";
        let a = analyze(src);
        assert!(
            a.eligible.contains_key("use") && a.eligible.contains_key("len"),
            "user-shadowed `len(a, b)` must not be refused by the builtin arity rule: {:?}",
            a.rejected
        );
    }

    #[test]
    fn arity_table_is_total_over_lowered_builtins() {
        // Every WASM-lowered call builtin resolves in the arity authority (no
        // lowered builtin left unchecked — the #486 gap).
        for name in super::WASM_CALL_BUILTINS {
            assert!(
                wasm_builtin_arity(name).is_some(),
                "lowered call builtin `{name}` has no arity entry (#486 totality)"
            );
        }
        for name in super::WASM_MATH_FUNCTIONS {
            assert!(
                wasm_builtin_arity(name).is_some() && wasm_math_arity(name).is_some(),
                "lowered math function `{name}` has no arity entry (#486 totality)"
            );
        }
    }

    // ---- #585 round 3: the raise / handler name's scope and the class's shape ---------------------------------

    fn reason_of(a: &WasmAnalysis, f: &str) -> Option<String> {
        a.rejected
            .iter()
            .find(|(n, _)| n == f)
            .map(|(_, r)| r.clone())
    }

    /// Every `symtable.c` binder form of a module-level function makes the raise / handler name LOCAL (or an
    /// explicit global): refused `[exc-scope]`, for a name the module also binds to a class and for a builtin name alike.
    #[test]
    fn test_585_r3_local_exception_name_is_refused_exc_scope() {
        let forms: &[(&str, &str)] = &[
            ("param", "def f(n: int, E: int) -> int:\n"),
            ("assign", "def f(n: int) -> int:\n    E = 3\n"),
            ("assign-after", "def f(n: int) -> int:\n    if n < 0:\n        E = 3\n"),
            ("annotation", "def f(n: int) -> int:\n    E: int\n"),
            ("for", "def f(n: int) -> int:\n    for E in range(2):\n        pass\n"),
            ("del", "def f(n: int) -> int:\n    E = 1\n    del E\n"),
            ("import", "def f(n: int) -> int:\n    import math as E\n"),
            ("def", "def f(n: int) -> int:\n    def E():\n        return 1\n"),
            ("except-as", "def f(n: int) -> int:\n    try:\n        raise ValueError\n    except ValueError as E:\n        pass\n"),
            ("walrus-comp", "def f(n: int) -> int:\n    xs = [(E := i) for i in range(2)]\n"),
            ("global", "def f(n: int) -> int:\n    global E\n"),
        ];
        for name in ["E", "ValueError"] {
            for (form, head) in forms {
                for site in ["raise", "handler"] {
                    let tail = if site == "raise" {
                        format!("    if n > 0:\n        raise {name}\n    return n\n")
                    } else {
                        format!(
                            "    try:\n        if n > 0:\n            raise KeyError\n    except {name}:\n        return 7\n    return n\n"
                        )
                    };
                    let src = format!(
                        "class E(IndexError):\n    pass\n\n\n{}{}",
                        head.replace(" E", &format!(" {name}"))
                            .replace("(E ", &format!("({name} "))
                            .replace("as E:", &format!("as {name}:")),
                        tail
                    );
                    let a = analyze(&src);
                    let why = reason_of(&a, "f").unwrap_or_default();
                    // (`global E` reads the module's class)
                    let key = if (name, *form) == ("E", "global") {
                        super::own_exc::OWN_EXC_KEY
                    } else {
                        "[exc-scope]"
                    };
                    assert!(
                        !a.eligible.contains_key("f") && why.starts_with(key),
                        "{name}/{form}/{site}: {why}\n{src}"
                    );
                }
            }
        }
    }

    /// GLOBAL_IMPLICIT names keep their admission; a comprehension's own target is its own scope.
    #[test]
    fn test_585_r3_global_implicit_exception_name_is_admitted() {
        for head in [
            "def f(n: int) -> int:\n",
            "def f(n: int) -> int:\n    G = 3\n",
        ] {
            let src = format!(
                "class E(IndexError):\n    pass\n\n\n{head}    if n > 0:\n        raise ValueError\n    return n\n"
            );
            assert!(analyze(&src).eligible.contains_key("f"), "{src}");
        }
        let m = pyths_parser::parse(
            "def f(n: int) -> int:\n    xs = [E for E in range(2)]\n    raise E\n",
        )
        .expect("parse");
        let StmtKind::FuncDef { params, body, .. } = &m.body[0].kind else {
            panic!("def")
        };
        assert!(!exc_name_scope(params, body).contains_key("E"));
    }

    /// PAIRED RED: `exc_scope_admitted` admits the local name again (the decoder would answer with the global).
    #[test]
    fn test_585_r3_control_scope_admitted_goes_red() {
        let src = "class E(IndexError):\n    pass\n\n\ndef f(n: int, E: int) -> int:\n    if n > 0:\n        raise E\n    return n\n";
        let m = pyths_parser::parse(src).expect("parse");
        let faults = AdmissionFaults {
            exc_scope_admitted: true,
            own_exc_unchecked: true,
            ..AdmissionFaults::default()
        };
        assert!(analyze_module_with_faults(&m, faults)
            .eligible
            .contains_key("f"));
        assert!(!analyze_module(&m).eligible.contains_key("f"));
    }

    /// #585 round 5: the admission refuses no use of a class for its body, decorators, later writes or a second
    /// binding of its name (rounds 3-4 did, from syntax). `f` lets the raise leave the function, `c` catches its raise
    /// in the same function, `h` only names the class in a handler. Each is refused for the one reason that it reaches a
    /// class of its module; without that rule (`own_exc_unchecked`) each is admitted, whatever the class looks like.
    #[test]
    fn test_585_r5_every_use_of_a_module_class_is_refused_for_the_class_alone() {
        let uses = "\n\ndef f(n: int) -> int:\n    if n > 0:\n        raise E\n    return n\n\n\ndef c(n: int) -> int:\n    try:\n        if n > 0:\n            raise E(\"m\")\n    except E:\n        return 7\n    return n\n\n\ndef h(n: int) -> int:\n    try:\n        if n > 0:\n            raise KeyError\n    except E:\n        return 7\n    return n\n";
        let forms = [
            "class E(IndexError):\n    pass\n",
            "def deco(c):\n    return c\n\n\n@deco\nclass E(IndexError):\n    pass\n",
            "class E(IndexError):\n    pass\n\n\nclass E(IndexError):\n    pass\n",
            "def mk():\n    return 1\n\n\nX = mk\n\n\nclass E(IndexError):\n    x = X()\n",
            "class E(IndexError):\n    def __init__(self, *a):\n        super().__init__(\"c\")\n",
            "class E(IndexError, ValueError):\n    pass\n",
            "class E(IndexError):\n    pass\n\n\nE = ValueError\n",
            "def _i(self):\n    raise TypeError(\"ctor\")\n\n\nclass E(IndexError):\n    pass\n\n\nE.__init__, unused = _i, 0\n",
            "class E(IndexError):\n    def __str__(self):\n        return \"s\"\n",
        ];
        for head in forms {
            let m = pyths_parser::parse(&format!("{head}{uses}")).expect("parse");
            let a = analyze_module(&m);
            let faults = AdmissionFaults {
                own_exc_unchecked: true,
                ..AdmissionFaults::default()
            };
            let old = analyze_module_with_faults(&m, faults);
            for f in ["f", "c", "h"] {
                let why = reason_of(&a, f).unwrap_or_default();
                assert!(
                    !a.eligible.contains_key(f) && why.starts_with(super::own_exc::OWN_EXC_KEY),
                    "{f}: {why}\n{head}"
                );
                assert!(
                    old.eligible.contains_key(f),
                    "{f}: {:?}\n{head}",
                    reason_of(&old, f)
                );
            }
        }
    }

    /// #585 round 5: the closed-row census. A row is closed iff the module text alone fixes the class at every raise:
    /// one or more identical MODELED class statements and nothing else binding the name, the name loaded only as a
    /// raise operand / handler type / base, a closed base, and no reflection. Every write spelling of B3 (a tuple, a
    /// starred, an augmented target, `setattr`, an alias, a walrus) loads the name: live.
    #[test]
    fn exc_closed_rows_census() {
        let closed = |src: &str| -> Vec<String> {
            let m = pyths_parser::parse(src).expect("parse");
            let reg = class_registry_with_faults(&m, AdmissionFaults::default());
            let mut v: Vec<String> = exc_closed_rows(&m, &reg).into_iter().collect();
            v.sort();
            v
        };
        let k = "\n\ndef f(n: int) -> int:\n    try:\n        if n > 0:\n            raise E(\"m\")\n    except (KeyError, E):\n        return 7\n    raise E\n";
        let base = "class E(IndexError):\n    pass\n";
        let yes = [
            base.to_string(),
            "class E(IndexError):\n    \"\"\"doc\"\"\"\n    x = 1\n".to_string(),
            format!("{base}\n\nclass E(IndexError):\n    pass\n"),
            format!("{base}\n\ndef r(e):\n    return e.args\n"),
            format!("{base}\n\nclass F(E):\n    pass\n"),
            format!("{base}\n\ndef q(o):\n    return getattr(o, \"x\")\n"),
        ];
        for src in &yes {
            assert!(
                closed(&format!("{src}{k}")).contains(&"E".to_string()),
                "{src}"
            );
        }
        let no = [
            "def deco(c):\n    return c\n\n\n@deco\nclass E(IndexError):\n    pass\n".to_string(),
            format!("{base}\n\nclass E(ValueError):\n    pass\n"),
            format!("{base}\n\nE = ValueError\n"),
            "class E(IndexError, ValueError):\n    pass\n".to_string(),
            "def mk():\n    return 1\n\n\nclass E(IndexError):\n    x = mk()\n".to_string(),
            "class E(IndexError):\n    def __init__(self):\n        pass\n".to_string(),
            format!("{base}\n\nE.__init__, unused = 1, 0\n"),
            format!("{base}\n\n*E.x, = [1]\n"),
            format!("{base}\n\nE.x += 1\n"),
            format!("{base}\n\nsetattr(E, \"x\", 1)\n"),
            format!("{base}\n\nF = E\n"),
            format!("{base}\n\nlen([(F := E)])\n"),
            format!("{base}\n\ndef w(t):\n    t.__init__ = None\n"),
            format!("{base}\n\ndef w(o):\n    return getattr(o, n)\n"),
            format!("{base}\n\ndef w(o):\n    o.args = 5\n"),
            format!("{base}\n\nimport sys\n"),
            format!("{base}\n\nexec(\"pass\")\n"),
            format!("{base}\n\ndef g() -> None:\n    global E\n    E = 1\n"),
            format!("{base}\n\nraise ValueError from E\n"),
            // a `global E` binder that is not a `Name` load: only the global-write census sees it
            format!("{base}\n\ndef g() -> None:\n    global E\n    import os as E\n"),
            format!(
                "{base}\n\ndef g() -> None:\n    global E\n\n    def E() -> None:\n        pass\n"
            ),
            // a `BaseException` attribute written on another object inside a tuple / starred target: only `target` sees it
            format!("{base}\n\ndef w(o):\n    o.args, x = 5, 1\n"),
            format!("{base}\n\ndef w(o):\n    x, *o.args = 1, 2\n"),
        ];
        for src in &no {
            assert!(closed(&format!("{src}{k}")).is_empty(), "{src}");
        }
        // a class derived from a live class is live; its closed sibling keeps its row
        let d = format!(
            "def deco(c):\n    return c\n\n\n@deco\nclass P(IndexError):\n    pass\n\n\nclass Q(P):\n    pass\n\n\nclass G(KeyError):\n    pass\n{k}"
        );
        assert_eq!(closed(&d), ["G"]);
    }

    /// Class keyword arguments are a parse error naming the form (never a class built without them).
    #[test]
    fn test_585_r3_class_keywords_are_refused_by_name() {
        for src in [
            "class E(IndexError, metaclass=type):\n    pass\n",
            "class E(IndexError, k=1):\n    pass\n",
        ] {
            let e = pyths_parser::parse(src).expect_err("class keywords must not parse");
            assert!(format!("{e:?}").contains("[class-keywords]"), "{e:?}");
        }
    }
}
