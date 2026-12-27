//! A.4 A4-R + A4-O (spec `specs/22-10-26-lib-a4-string-subset`, plan R.7 / O.1-O.5; requirements §6.2, §8.3-§8.5):
//! the TYPED admission of the string subset, for EXPLICIT requests only (decision Q1, R-A4-70).
//!
//! A4-R admitted the minimal set that exercises the representation (`str` parameters, `str` / `str | None` returns,
//! literals, `len`, `==` / `!=`, `+`, `s[i]`, calls between string functions, the str conditional, `str` locals).
//! A4-O adds every A.4 row of requirements §6.2 except "convert out": the structural methods (bound by the ONE
//! binder, `str_binder.rs`), slicing, truth, ordering, membership, `*`, `+=`, iteration and comprehensions, `ord`,
//! `isinstance`, and the in-kernel `list[str]` / `tuple[str, ...]` values (never at a boundary, D-A4). EVERY other
//! form that touches a `str` value is refused here with a named reason (A4-F / A4-E / MU3 own it), so the codegen
//! only ever sees the forms it lowers (D-A8: one that slips through is an internal compiler error there).
//!
//! In STR_MODE (`wasm_analysis::StrModeGuard`, set only after this typer accepted the body) the syntactic
//! `check_expr` admits the A4-O SYNTAX; this typer is the authority on which instances of it are admitted, the
//! non-str ones included (a numeric list comprehension or tuple in a str kernel is refused here, by name).
//!
//! The typer is deliberately conservative: a local has ONE kind for the whole function (a local assigned two str
//! kinds, a str local rebound as a numeric loop target are refused), and an expression whose kind it cannot decide
//! is never a `str`.

use std::borrow::Cow;
use std::collections::{BTreeSet, HashMap, HashSet};

use pyths_syntax::ast::{Expr, ExprKind, Module, Stmt, StmtKind};
use pyths_syntax::operators::{BinOp, UnaryOp};
use pyths_types::types::{resolve_type, Type};

use super::AdmissionFaults;

/// A.4 A4-F: the formatting forms (their admission, and the ONE syntactic reading the codegen shares).
pub mod fmt_admit;

/// The request kind of a top-level def (R-A4-70): `@wasm` on the def (the pip `@wasm` / `wasm(f)`
/// kernel source carries it, as does a `.ps` `@wasm`); every other def is automatic routing.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RequestKind {
    Auto,
    Explicit,
}

impl RequestKind {
    /// THE request-kind derivation: one source, the def's decorator list.
    pub fn of(decorators: &[Expr]) -> RequestKind {
        if decorators
            .iter()
            .any(|d| matches!(&d.kind, ExprKind::Name(n) if n == "wasm"))
        {
            RequestKind::Explicit
        } else {
            RequestKind::Auto
        }
    }

    /// Whether string admission applies. The `auto_admits_str` mutant (V-A4-14) ignores the kind.
    pub fn admits_str(self, faults: AdmissionFaults) -> bool {
        self == RequestKind::Explicit || faults.auto_admits_str
    }
}

/// A.4 S-1 (Fable r1): THE no-op string statement predicate. A statement that is ONLY a string
/// literal (a docstring, or any bare string statement) evaluates a constant and discards it: it is
/// a no-op in CPython and holds no str VALUE. It never makes a function a str kernel, is never
/// typed, never hoisted, never pooled and never emitted. (A bare f-string is NOT a no-op: its
/// replacement fields evaluate.)
pub fn is_noop_str_stmt(s: &Stmt) -> bool {
    matches!(&s.kind, StmtKind::Expr(e) if matches!(e.kind, ExprKind::StringLiteral(_)))
}

/// A.4 S-1: THE explicit-request view of a module, the one place a no-op string statement leaves
/// the WASM pipeline. Every top-level def that is an EXPLICIT request (`RequestKind::of`, R-A4-70)
/// has its no-op string statements (`is_noop_str_stmt`) removed from its body and every same-scope
/// nested block (a block emptied by the removal keeps one `pass`); nested defs / classes and every
/// automatic-routing def are untouched, so automatic routing keeps today's admission byte for
/// byte. Both the admission (`analyze_module_with_faults`) and the emitter (`emit_module`) read
/// this view, so an explicit `@wasm` kernel with a docstring is admitted and emitted exactly as its
/// undocumented twin. `Cow::Borrowed` (no copy) whenever no explicit def holds such a statement.
pub fn explicit_noop_view(module: &Module) -> Cow<'_, Module> {
    fn holds(body: &[Stmt]) -> bool {
        let mut hit = false;
        pyths_syntax::walk::walk_stmts(body, &mut |s| hit |= is_noop_str_stmt(s));
        hit
    }
    fn strip(body: &mut Vec<Stmt>, span: pyths_syntax::span::Span) {
        body.retain(|s| !is_noop_str_stmt(s));
        for s in body.iter_mut() {
            let sp = s.span;
            match &mut s.kind {
                StmtKind::If {
                    body,
                    elif_clauses,
                    else_body,
                    ..
                } => {
                    strip(body, sp);
                    for (_, b) in elif_clauses {
                        strip(b, sp);
                    }
                    if let Some(b) = else_body {
                        strip(b, sp);
                    }
                }
                StmtKind::While {
                    body, else_body, ..
                }
                | StmtKind::For {
                    body, else_body, ..
                } => {
                    strip(body, sp);
                    if let Some(b) = else_body {
                        strip(b, sp);
                    }
                }
                StmtKind::Try {
                    body,
                    handlers,
                    else_body,
                    finally_body,
                } => {
                    strip(body, sp);
                    for h in handlers {
                        strip(&mut h.body, sp);
                    }
                    for b in [else_body, finally_body].into_iter().flatten() {
                        strip(b, sp);
                    }
                }
                StmtKind::With { body, .. } => strip(body, sp),
                StmtKind::Match { cases, .. } => {
                    for c in cases {
                        strip(&mut c.body, sp);
                    }
                }
                _ => {}
            }
        }
        if body.is_empty() {
            body.push(Stmt {
                kind: StmtKind::Pass,
                span,
            });
        }
    }
    let explicit_with_noop = |s: &Stmt| {
        matches!(&s.kind, StmtKind::FuncDef { decorator_list, body, .. }
            if RequestKind::of(decorator_list) == RequestKind::Explicit && holds(body))
    };
    if !module.body.iter().any(explicit_with_noop) {
        return Cow::Borrowed(module);
    }
    let mut m = module.clone();
    for s in m.body.iter_mut() {
        if explicit_with_noop(s) {
            let sp = s.span;
            if let StmtKind::FuncDef { body, .. } = &mut s.kind {
                strip(body, sp);
            }
        }
    }
    Cow::Owned(m)
}

/// The return annotation of an explicit request, with the PEP 604 `X | None` / `None | X` spelling
/// resolved to `Optional[X]` (B-2: `pyths_types::resolve_type` is unchanged for every other caller,
/// so the JS backend and every numeric module keep their bytes).
pub fn resolve_return(ann: &Expr) -> Type {
    if let ExprKind::BinOp {
        left,
        op: BinOp::BitOr,
        right,
    } = &ann.kind
    {
        let is_none = |e: &Expr| {
            matches!(&e.kind, ExprKind::NoneLiteral)
                || matches!(&e.kind, ExprKind::Name(n) if n == "None")
        };
        if is_none(right) && !is_none(left) {
            return Type::Optional(Box::new(resolve_type(left)));
        }
        if is_none(left) && !is_none(right) {
            return Type::Optional(Box::new(resolve_type(right)));
        }
    }
    resolve_type(ann)
}

/// `str | None` (either spelling) — the one optional return A4-R admits.
pub fn is_opt_str(t: &Type) -> bool {
    matches!(t, Type::Optional(inner) if **inner == Type::Str)
}

/// The explicit-request parameter predicate: the #364 numeric-kernel params plus `str`.
pub fn is_explicit_kernel_param(t: &Type) -> bool {
    super::is_numeric_kernel_param(t) || *t == Type::Str
}

/// The explicit-request return predicate: the #364 scalar returns plus `str` and `str | None`.
pub fn is_explicit_wasm_return(t: &Type) -> bool {
    super::is_scalar_wasm_return(t) || *t == Type::Str || is_opt_str(t)
}

/// The string kind of a value in the typer (A4-O: the in-kernel `list[str]` / `tuple[str, ...]` kinds and the
/// int / bool kinds the codegen needs for a str kernel's locals).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum K {
    Str,
    OptStr,
    NoneLit,
    /// an in-kernel `list[str]` (D-A4: never at a boundary)
    List,
    /// an in-kernel `tuple[str, ...]` of a STATIC length
    Tuple(usize),
    Int,
    Bool,
    Float,
    /// a number of an undecided kind (the numeric typer decides it)
    Other,
}

impl K {
    fn of(t: &Type) -> K {
        match t {
            Type::Str => K::Str,
            t if is_opt_str(t) => K::OptStr,
            Type::Int => K::Int,
            Type::Bool => K::Bool,
            Type::Float => K::Float,
            _ => K::Other,
        }
    }
    fn stringy(self) -> bool {
        matches!(
            self,
            K::Str | K::OptStr | K::NoneLit | K::List | K::Tuple(_)
        )
    }
    /// an index / count / width: CPython takes an int or a bool (`__index__`); an undecided number kind is
    /// admitted here and lowered only if the codegen types it i64 / i32 (a float is refused there, never cast)
    fn integral(self) -> bool {
        matches!(self, K::Int | K::Bool | K::Other)
    }
    /// a value whose truth A4-O lowers (`if s`, `not s`, `bool(s)`, `and` / `or`)
    fn truthable(self) -> bool {
        matches!(self, K::Str | K::OptStr | K::List | K::Tuple(_)) || !self.stringy()
    }
    /// The type the codegen pre-declares for a local of this kind (`None`: the numeric typer decides).
    fn local_type(self) -> Option<Type> {
        Some(match self {
            K::Str => Type::Str,
            K::OptStr => Type::Optional(Box::new(Type::Str)),
            K::List => Type::List(Box::new(Type::Str)),
            K::Tuple(n) => Type::Tuple(vec![Type::Str; n]),
            K::Int => Type::Int,
            K::Bool => Type::Bool,
            K::NoneLit | K::Float | K::Other => return None,
        })
    }
}

/// A callee's signature, as the typer sees it.
pub struct Sig {
    pub params: Vec<Type>,
    pub ret: Type,
}

/// Does the function touch a string at all (its signature, or a str / f-string literal, or a
/// `None` value, anywhere in a VALUE position of its body; `raise` / `assert` messages excluded)?
pub fn touches_str(params: &[(String, Type)], ret: &Type, body: &[Stmt]) -> bool {
    if params.iter().any(|(_, t)| K::of(t).stringy()) || K::of(ret).stringy() {
        return true;
    }
    let mut hit = false;
    for s in body {
        value_exprs_of_stmt(s, &mut |e| {
            pyths_syntax::walk::walk_expr(e, &mut |x| {
                hit |= matches!(
                    x.kind,
                    ExprKind::StringLiteral(_) | ExprKind::FString { .. }
                );
            })
        });
    }
    hit
}

/// Every value expression of a statement and its nested blocks (not into nested defs), skipping
/// `raise` arguments and `assert` messages (the message channel, not a str value).
fn value_exprs_of_stmt(s: &Stmt, f: &mut dyn FnMut(&Expr)) {
    match &s.kind {
        StmtKind::Raise(..) => {}
        StmtKind::Assert { test, .. } => f(test),
        StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. } => {}
        _ => {
            pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| f(e));
            pyths_syntax::walk::for_each_child_body(s, &mut |b| {
                for t in b {
                    value_exprs_of_stmt(t, f);
                }
            });
        }
    }
}

/// A literal that would hold a lone surrogate in CPython (R-U-W5). The `.ps` lexer refuses a str
/// literal whose escape decodes to a lone surrogate (`refusal:lone-surrogate-literal`, #603), so
/// no decoded literal reaches this check holding one; what remains is the escape SPELLING kept as
/// text (a raw literal, an escaped backslash), which is refused here too (conservative: an
/// over-refusal keeps the function on its CPython/JS path, never a wrong value).
pub fn literal_has_lone_surrogate(s: &str) -> bool {
    let b = s.as_bytes();
    let mut i = 0;
    while i + 1 < b.len() {
        if b[i] == b'\\' && (b[i + 1] == b'u' || b[i + 1] == b'U') {
            let w = if b[i + 1] == b'u' { 4 } else { 8 };
            if let Some(hex) = s.get(i + 2..i + 2 + w) {
                if let Ok(v) = u32::from_str_radix(hex, 16) {
                    if (0xD800..=0xDFFF).contains(&v) {
                        return true;
                    }
                }
            }
        }
        i += 1;
    }
    // a surrogate code point never survives in a Rust `String`; the escape spelling is the tell
    false
}

/// The builtin names A4-O lowers statically in a str kernel (beside A4-R's `len`); a module binding or a user def
/// of the same name wins (the #491 shadow authority demotes the caller first; the typer never lowers a shadow).
pub const A4O_BUILTINS: &[&str] = &["len", "ord", "isinstance", "bool", "type"];

/// E9: the reserved prefix of the engine rewrite's hidden str local (`pyths_codegen_wasm::engine::STR_ITER_SEQ`, the
/// same spelling: pinned by that crate's test)
pub const STR_ITER_SEQ: &str = "$pyths_iterseq";

/// THE list of builtin names a str kernel lowers statically (A4-O's structural set plus A4-F's formatting set):
/// the one predicate `wasm_analysis` consults at both seams (`check_expr`'s whitelist and the #491
/// `call_consistency_fixpoint` demotion). The typed str checker admits each call against the binding of the name
/// (`Typer::is_builtin`); a user def / local / module binding of the name is never lowered.
pub fn is_str_kernel_builtin(n: &str) -> bool {
    A4O_BUILTINS.contains(&n) || fmt_admit::FORMAT_BUILTINS.contains(&n)
}

struct Typer<'a> {
    fname: &'a str,
    /// a `str` / `str | None` value was typed somewhere in the body
    saw: bool,
    /// E2.2a: a `str` / `str | None` value (only: not a list or tuple) was typed somewhere in the body
    saw_str: bool,
    /// E2.2: a formatted field needs the number-to-text codec (its typed kind is not a plain str field)
    needs_codec: bool,
    /// the admission typer (refuses every form outside the subset); false = the automatic-routing
    /// scan, which only looks for a str value and refuses only str-kinded forms
    strict: bool,
    ret: K,
    env: HashMap<String, K>,
    sigs: &'a HashMap<String, Sig>,
    /// S-3: the module-level (non-def) bindings this function can read, i.e. not shadowed by one
    /// of its params / locals (strict mode only; empty for the non-strict scans)
    globals: &'a HashSet<String>,
    faults: AdmissionFaults,
    /// the names of the enclosing str `for` loops (a nested str loop rebinding one is refused: the codegen's
    /// per-target loop temps would alias)
    str_loops: Vec<String>,
    /// the parameter names (their kind is fixed by the signature)
    params: HashSet<String>,
    /// the comprehension variables (each a `str` local of the codegen; `comp_scope_problem` refused every other
    /// use of the name)
    comp_vars: HashSet<String>,
    /// A4-F: the static kinds of the formatted operands (strict mode only; empty for the scans)
    fmt: fmt_admit::FmtEnv,
    /// MU3: the `pyths_ucd` entries the admitted forms read (`str_binder::ucd_entries`)
    ucd: BTreeSet<&'static str>,
    /// E9: the codec parse entries the admitted `int(s)` / `float(s)` forms call (`parse_int`, `parse_float`)
    parse: BTreeSet<&'static str>,
}

fn refuse<T>(fname: &str, what: impl std::fmt::Display) -> Result<T, String> {
    Err(format!(
        "[A.4 str-form-not-admitted] `{fname}`: {what} is not supported in a \
         compiled kernel yet; the function stays on the CPython/JS path"
    ))
}

/// A.4 codex r1 B2: the refusal of a str value in an array (frozen, #493a) kernel. Same closed tag
/// as every other A4-R admission refusal (R-A4-80 `str-form-not-admitted`).
pub fn refuse_frozen_str(fname: &str) -> String {
    format!(
        "[A.4 str-form-not-admitted] `{fname}`: a str value in an array kernel (a function with an \
         `Array[...]` parameter) is not supported: the array-kernel boundary carries no str; the function \
         stays on the CPython/JS path"
    )
}

/// The result kind of an admitted str method.
fn method_result(m: &str) -> K {
    match m {
        "find" | "rfind" | "index" | "rindex" | "count" => K::Int,
        "startswith" | "endswith" | "isascii" | "isalpha" | "isdigit" | "isdecimal"
        | "isnumeric" | "isalnum" | "isspace" | "isupper" | "islower" | "istitle"
        | "isprintable" | "isidentifier" => K::Bool,
        "split" | "rsplit" | "splitlines" => K::List,
        "partition" | "rpartition" => K::Tuple(3),
        _ => K::Str,
    }
}

/// The type names `isinstance` answers statically (R-A4-23): a literal name or `type(None)`.
fn isinstance_type_name(e: &Expr) -> Option<&'static str> {
    match &e.kind {
        ExprKind::Name(n) => match n.as_str() {
            "str" => Some("str"),
            "int" => Some("int"),
            "float" => Some("float"),
            "bool" => Some("bool"),
            _ => None,
        },
        ExprKind::Call {
            func, args, kwargs, ..
        } if kwargs.is_empty()
            && args.len() == 1
            && matches!(&func.kind, ExprKind::Name(n) if n == "type")
            && super::str_binder::is_none_literal(&args[0]) =>
        {
            Some("NoneType")
        }
        _ => None,
    }
}

/// The type-name set of an `isinstance` second argument (a name, `type(None)`, or a tuple of them, nested), or
/// `None` when it is not a literal spelling.
pub fn isinstance_types(e: &Expr) -> Option<Vec<&'static str>> {
    match &e.kind {
        ExprKind::Tuple(elts) => {
            let mut out = Vec::new();
            for x in elts {
                out.extend(isinstance_types(x)?);
            }
            Some(out)
        }
        _ => isinstance_type_name(e).map(|n| vec![n]),
    }
}

impl Typer<'_> {
    fn no<T>(&self, what: impl std::fmt::Display) -> Result<T, String> {
        refuse(self.fname, what)
    }

    fn ty(&mut self, e: &Expr) -> Result<K, String> {
        let k = self.ty_inner(e)?;
        if matches!(k, K::Str | K::OptStr | K::List | K::Tuple(_)) {
            self.saw = true;
        }
        if matches!(k, K::Str | K::OptStr) {
            self.saw_str = true;
        }
        Ok(k)
    }

    /// A builtin call name the typer may lower: not a user def, not a module binding, not a local.
    /// THE shadow authority of the str typer (#491 class): `n` is the builtin iff no user def, no module-level
    /// binding (S-3 `globals`) and no local / parameter of this function spells it. Every lowered builtin
    /// (`len`, `ord`, `bool`, `isinstance` and its class names, `type`, A4-F's `str` / `repr` / `format`) is
    /// admitted through it.
    pub(super) fn is_builtin(&self, n: &str) -> bool {
        !self.sigs.contains_key(n) && !self.globals.contains(n) && !self.env.contains_key(n)
    }

    /// The truth value of `e` (an `if` / `while` / `assert` / conditional test, `not`, `bool()`).
    fn truth(&mut self, e: &Expr) -> Result<(), String> {
        let k = self.ty(e)?;
        if !k.truthable() {
            return self.no("the truth value of a None literal");
        }
        Ok(())
    }

    /// The iterable of a str `for` / comprehension: a str (its code points), a `list[str]`, a `tuple[str, ...]`.
    fn str_iterable(&mut self, iter: &Expr) -> Result<Option<K>, String> {
        let k = self.ty(iter)?;
        Ok(match k {
            K::Str | K::List | K::Tuple(_) => Some(k),
            K::OptStr | K::NoneLit => return self.no("a `for` over a `str | None` value"),
            _ => None,
        })
    }

    /// A list comprehension / generator expression over a str iterable producing `str` elements.
    fn comprehension(
        &mut self,
        elt: &Expr,
        generators: &[pyths_syntax::ast::Comprehension],
    ) -> Result<K, String> {
        let [g] = generators else {
            return self.no("a comprehension with more than one `for` clause");
        };
        if g.is_async {
            return self.no("an async comprehension");
        }
        let ExprKind::Name(var) = &g.target.kind else {
            return self.no("a comprehension whose target is not a plain name");
        };
        if self.str_iterable(&g.iter)?.is_none() {
            return self
                .no("a comprehension over a value that is not a str / list[str] / tuple[str]");
        }
        // Python 3 scoping: the comprehension variable is local to the comprehension (`comp_scope_problem`
        // refused any use of the name outside it, so the codegen gives it one `str` local)
        self.comp_vars.insert(var.clone());
        let saved = self.env.insert(var.clone(), K::Str);
        let res = (|| {
            for c in &g.ifs {
                self.truth(c)?;
            }
            if self.ty(elt)? != K::Str {
                return self.no(
                    "a comprehension whose element is not a str (only list[str] is in-kernel)",
                );
            }
            Ok(K::List)
        })();
        match saved {
            Some(k) => self.env.insert(var.clone(), k),
            None => self.env.remove(var),
        };
        res
    }

    /// `join`'s argument: a list / tuple (value or display), a list comprehension, a generator, or a str.
    fn join_arg(&mut self, a: &Expr) -> Result<(), String> {
        if let ExprKind::GeneratorExp { elt, generators } = &a.kind {
            self.comprehension(elt, generators)?;
            return Ok(());
        }
        match self.ty(a)? {
            K::Str | K::List | K::Tuple(_) => Ok(()),
            _ => self.no("`join` of a value that is not a str iterable"),
        }
    }

    /// `translate`'s argument (U-4's limit): a constant `str.maketrans(...)` over literals, `str` being the builtin.
    /// The table is compile-time data: its literals are never typed as values.
    fn table_arg(&mut self, a: &Expr) -> Result<(), String> {
        use super::str_binder::{encode_table, trans_table};
        if !self.is_builtin("str") {
            return self.no("`translate` with a `str.maketrans` this module / function rebinds");
        }
        trans_table(a)
            .and_then(|t| encode_table(&t))
            .map(|_| ())
            .or_else(|w| {
                self.no(format!(
                    "`.translate()` with {w} (only a constant table is supported)"
                ))
            })
    }

    fn slot_kind(
        &mut self,
        m: &str,
        kind: super::str_binder::Kind,
        a: &Expr,
    ) -> Result<(), String> {
        use super::str_binder::Kind as B;
        if kind == B::Iterable {
            return self.join_arg(a);
        }
        if kind == B::Table {
            return self.table_arg(a);
        }
        let k = self.ty(a)?;
        if self.faults.binder_dict_positional {
            return Ok(()); // V-A4-8's `binder_dict_positional` mutant: the slot's type check skipped
        }
        let ok = match kind {
            B::Str => k == K::Str,
            B::StrOrTuple => matches!(k, K::Str | K::Tuple(_)),
            B::Bound => k.integral() || k == K::NoneLit,
            B::Int => k.integral(),
            B::OptStr => matches!(k, K::Str | K::NoneLit),
            B::Iterable | B::Table => unreachable!(),
        };
        if !ok {
            return self.no(format!(
                "`.{m}()` with an argument CPython rejects for its {kind:?} parameter"
            ));
        }
        Ok(())
    }

    fn method_call(
        &mut self,
        recv: K,
        attr: &str,
        args: &[Expr],
        kwargs: &[pyths_syntax::ast::Keyword],
    ) -> Result<K, String> {
        match recv {
            K::Str => {}
            K::OptStr | K::NoneLit => {
                return self.no(format!(
                    "the str method `.{attr}()` on an un-narrowed `str | None` value (OQ-A)"
                ))
            }
            K::List if attr == "append" => {
                return self.no("`append` outside an expression statement")
            }
            _ => return self.no(format!("the method `.{attr}()` of a list / tuple")),
        }
        // V-A4-17's planted admission (`admit_str_unlowered`): `.expandtabs()` reaches the codegen's str method arm,
        // which must be an internal compiler error.
        if self.faults.admit_str_unlowered
            && attr == "expandtabs"
            && args.is_empty()
            && kwargs.is_empty()
        {
            return Ok(K::Str);
        }
        let bound = super::str_binder::bind(attr, args, kwargs, self.faults)
            .map_err(|e| e.replacen("] ", &format!("] `{}`: ", self.fname), 1))?;
        let sig = super::str_binder::signature(attr).expect("a bound method has a signature");
        for (q, s) in sig.iter().zip(bound.slots.iter()) {
            if let Some(a) = s {
                self.slot_kind(attr, q.kind, a)?;
            }
        }
        let ws = super::str_binder::is_ws_slot(bound.slots.first().copied().flatten());
        self.ucd
            .extend(super::str_binder::ucd_entries(attr, ws).iter().copied());
        Ok(method_result(attr))
    }

    fn ty_inner(&mut self, e: &Expr) -> Result<K, String> {
        // A4-F: `str()` / `repr()` / f-strings / `format()` / `'...'.format()` (fmt_admit.rs)
        if let Some(r) = self.ty_format(e) {
            return r;
        }
        let f = self.fname;
        Ok(match &e.kind {
            ExprKind::StringLiteral(s) => {
                if literal_has_lone_surrogate(s) && !self.faults.lone_surrogate_literal_admitted {
                    return Err(format!(
                        "[lone-surrogate] `{f}`: a string literal holds a lone surrogate (a \
                         WASM str is UTF-8 and has no lone surrogate); the function stays on the \
                         CPython/JS path"
                    ));
                }
                K::Str
            }
            ExprKind::FString { .. } => return refuse(f, "an f-string"),
            ExprKind::NoneLiteral => K::NoneLit,
            ExprKind::IntLiteral(_) | ExprKind::BigIntLiteral(_) => K::Int,
            ExprKind::BoolLiteral(_) => K::Bool,
            ExprKind::FloatLiteral(_) => K::Float,
            ExprKind::ImagLiteral(_) | ExprKind::BytesLiteral(_) => K::Other,
            ExprKind::Name(n) => {
                // S-3: a module-level binding is not a typed value of this function: refused by
                // name (the codegen would type it as a number, a wrong-text refusal)
                if self.strict && !self.env.contains_key(n) && self.globals.contains(n) {
                    return refuse(
                        f,
                        format!("a read of the module-level binding `{n}` (a module global)"),
                    );
                }
                self.env.get(n).copied().unwrap_or(K::Other)
            }
            ExprKind::BinOp { left, op, right } => {
                if matches!(op, BinOp::In | BinOp::NotIn | BinOp::Is | BinOp::IsNot) {
                    return self.compare_link(left, *op, right);
                }
                let (l, r) = (self.ty(left)?, self.ty(right)?);
                if !l.stringy() && !r.stringy() {
                    return Ok(match op {
                        BinOp::Div => K::Float,
                        BinOp::Add
                        | BinOp::Sub
                        | BinOp::Mul
                        | BinOp::FloorDiv
                        | BinOp::Mod
                        | BinOp::Pow
                            if l == K::Float || r == K::Float =>
                        {
                            K::Float
                        }
                        BinOp::Add | BinOp::Sub | BinOp::Mul | BinOp::FloorDiv | BinOp::Mod
                            if l == K::Int && r == K::Int =>
                        {
                            K::Int
                        }
                        BinOp::And | BinOp::Or if l == r => l,
                        _ => K::Other,
                    });
                }
                match op {
                    BinOp::Add if l == K::Str && r == K::Str => K::Str,
                    BinOp::Mul
                        if (l == K::Str && r.integral()) || (r == K::Str && l.integral()) =>
                    {
                        K::Str
                    }
                    // `and` / `or` of str kinds: the deciding operand (never re-typed, R-A4-22)
                    BinOp::Or
                        if matches!(l, K::Str | K::OptStr) && matches!(r, K::Str | K::OptStr) =>
                    {
                        if r == K::Str {
                            K::Str
                        } else {
                            K::OptStr
                        }
                    }
                    BinOp::And
                        if matches!(l, K::Str | K::OptStr) && matches!(r, K::Str | K::OptStr) =>
                    {
                        if l == K::Str && r == K::Str {
                            K::Str
                        } else {
                            K::OptStr
                        }
                    }
                    BinOp::Add => return refuse(f, "`+` of a str with a non-str operand"),
                    _ => {
                        return refuse(
                            f,
                            format!(
                            "the operator {op:?} on a str operand of these kinds ({l:?}, {r:?})"
                        ),
                        )
                    }
                }
            }
            ExprKind::UnaryOp { op, operand } => {
                let k = self.ty(operand)?;
                if k.stringy() {
                    if *op != UnaryOp::Not {
                        return refuse(f, format!("the unary operator {op:?} on a str"));
                    }
                    if !k.truthable() {
                        return refuse(f, "`not None`");
                    }
                    return Ok(K::Bool);
                }
                match op {
                    UnaryOp::Not => K::Bool,
                    UnaryOp::Neg | UnaryOp::Pos if k == K::Int => K::Int,
                    _ => K::Other,
                }
            }
            ExprKind::Compare { left, comparisons } => {
                if comparisons.len() == 1 {
                    let (op, r) = &comparisons[0];
                    return self.compare_link(left, *op, r);
                }
                let mut kinds = vec![self.ty(left)?];
                for (op, x) in comparisons {
                    if matches!(op, BinOp::In | BinOp::NotIn | BinOp::Is | BinOp::IsNot) {
                        return refuse(f, "a chained membership / identity comparison");
                    }
                    kinds.push(self.ty(x)?);
                }
                if kinds.iter().any(|k| k.stringy()) {
                    return refuse(f, "a chained comparison of str values");
                }
                K::Bool
            }
            ExprKind::Call {
                func: callee,
                args,
                kwargs,
                ..
            } => match &callee.kind {
                ExprKind::Attribute { value, attr, .. } => {
                    let rk = self.ty(value)?;
                    if rk.stringy() {
                        return self.method_call(rk, attr, args, kwargs);
                    }
                    if self.strict && !kwargs.is_empty() {
                        return refuse(f, "a keyword argument in a call");
                    }
                    for a in args {
                        if self.ty(a)?.stringy() {
                            return refuse(f, format!("a str argument to `.{attr}()`"));
                        }
                    }
                    if self.strict && !matches!(&value.kind, ExprKind::Name(m) if m == "math") {
                        return refuse(f, format!("the method `.{attr}()` of a non-str value"));
                    }
                    K::Other
                }
                // S-3: a keyword argument is named as such (not reported as a wrong arity)
                ExprKind::Name(n) if self.strict && !kwargs.is_empty() => {
                    return refuse(f, format!("a keyword argument in a call of `{n}`"))
                }
                _ if self.strict && !kwargs.is_empty() => {
                    return refuse(f, "a keyword argument in a call")
                }
                ExprKind::Name(n) if self.sigs.contains_key(n) => {
                    let (params, ret) = {
                        let s = &self.sigs[n];
                        (s.params.clone(), s.ret.clone())
                    };
                    if params.len() != args.len() && params.iter().any(|p| K::of(p).stringy()) {
                        return refuse(f, format!("a call of `{n}` with the wrong arity"));
                    }
                    for (a, p) in args.iter().zip(params.iter()) {
                        let ak = self.ty(a)?;
                        let pk = K::of(p);
                        if pk == K::Str && ak != K::Str {
                            return refuse(
                                f,
                                format!("a non-str argument to the str param of `{n}`"),
                            );
                        }
                        if pk != K::Str && ak.stringy() {
                            return refuse(
                                f,
                                format!("a str argument to a non-str param of `{n}`"),
                            );
                        }
                    }
                    K::of(&ret)
                }
                ExprKind::Name(n) if n == "len" && self.is_builtin(n) => {
                    let ks: Vec<K> = args.iter().map(|a| self.ty(a)).collect::<Result<_, _>>()?;
                    match ks.as_slice() {
                        [K::Str] | [K::OptStr] | [K::List] | [K::Tuple(_)] => K::Int,
                        [K::NoneLit] => return refuse(f, "`len(None)`"),
                        _ if ks.iter().any(|k| k.stringy()) => {
                            return refuse(f, "a `len` call with a str argument")
                        }
                        _ => K::Int,
                    }
                }
                ExprKind::Name(n) if n == "ord" && self.is_builtin(n) && self.strict => {
                    match args.as_slice() {
                        [a] if self.ty(a)? == K::Str => K::Int,
                        _ => return refuse(f, "`ord` of a value that is not one str"),
                    }
                }
                ExprKind::Name(n) if n == "bool" && self.is_builtin(n) && self.strict => {
                    match args.as_slice() {
                        [a] => {
                            let k = self.ty(a)?;
                            if !k.stringy() {
                                return refuse(
                                    f,
                                    "`bool()` of a number (not on the numeric whitelist)",
                                );
                            }
                            if !k.truthable() {
                                return refuse(f, "`bool(None)`");
                            }
                            K::Bool
                        }
                        _ => return refuse(f, "`bool` with other than one argument"),
                    }
                }
                ExprKind::Name(n) if n == "isinstance" && self.is_builtin(n) && self.strict => {
                    let [x, t] = args.as_slice() else {
                        return refuse(f, "`isinstance` with other than two arguments");
                    };
                    let xk = self.ty(x)?;
                    if !matches!(xk, K::Str | K::OptStr) {
                        return refuse(
                            f,
                            "`isinstance` of a value that is not a str / `str | None` (OQ-B)",
                        );
                    }
                    // review r1 B3 (the #491 shadow class): every class name must be THE builtin — a local /
                    // param / module binding / user def of `str` / `int` / `float` / `bool` (or of `type` in
                    // `type(None)`) re-means the test, so it is refused by name (CPython answers from the
                    // binding; the lowering answers statically)
                    let Some(names) = isinstance_types(t) else {
                        return refuse(
                            f,
                            "`isinstance` whose class is not a literal name / `type(None)` / tuple of them",
                        );
                    };
                    if let Some(shadowed) = names.iter().find_map(|n| {
                        let n = if *n == "NoneType" { "type" } else { n };
                        (!self.is_builtin(n)).then_some(n)
                    }) {
                        return refuse(
                            f,
                            format!(
                                "`isinstance` against `{shadowed}`, which this module / function rebinds (the \
                                 class operand must be the builtin)"
                            ),
                        );
                    }
                    K::Bool
                }
                // E9: `int(s)` / `int(s, base)` / `float(s)` of a str value, in an ENGINE module only (the scalar str
                // subset keeps the catch-all refusal below, text and bytes). CPython: `long_new_impl` ->
                // `PyLong_FromUnicodeObject` / `PyFloat_FromString`; the lowering is `str_ucd.rs`' `emit_str_parse`.
                ExprKind::Name(n)
                    if (n == "int" || n == "float")
                        && self.strict
                        && self.is_builtin(n)
                        && (super::engine_mode() || self.faults.parse_mode_unguarded) =>
                {
                    let ks: Vec<K> = args.iter().map(|a| self.ty(a)).collect::<Result<_, _>>()?;
                    if !ks.iter().any(|k| k.stringy()) {
                        if args.len() == 2 && n == "int" {
                            // CPython: `int() can't convert non-string with explicit base` (TypeError); no lowering
                            return refuse(f, "`int(x, base)` of a value that is not a str");
                        }
                        // a number argument: the numeric lowering's (unchanged)
                        return Ok(K::Other);
                    }
                    match (n.as_str(), ks.as_slice()) {
                        ("float", [K::Str]) => {
                            let sw = self.faults.parse_entry_swapped;
                            self.parse
                                .insert(if sw { "parse_int" } else { "parse_float" });
                            if self.faults.parse_float_kind_int {
                                K::Int
                            } else {
                                K::Float
                            }
                        }
                        ("int", [K::Str]) | ("int", [K::Str, K::Int | K::Bool]) => {
                            let sw = self.faults.parse_entry_swapped;
                            self.parse
                                .insert(if sw { "parse_float" } else { "parse_int" });
                            K::Int
                        }
                        ("int", [K::Str, _]) => {
                            return refuse(
                                f,
                                "an `int(s, base)` whose base is not an int / bool value",
                            )
                        }
                        (_, [K::OptStr] | [K::OptStr, _]) => {
                            return refuse(f, format!("`{n}()` of a `str | None` value"))
                        }
                        (_, [K::Str] | [K::Str, _]) => {
                            return refuse(f, format!("`{n}()` with this number of arguments"))
                        }
                        _ => return refuse(f, format!("`{n}()` of a value that is not one str")),
                    }
                }
                // `type(...)` is admitted only as `type(None)` inside an `isinstance` class operand (review r1 nit:
                // a true refusal with its own reason, not the rebinding text)
                ExprKind::Name(n) if n == "type" && self.is_builtin(n) && self.strict => {
                    return refuse(
                        f,
                        "a call of `type` outside an `isinstance` class operand (`type(None)` there is the only admitted form)",
                    );
                }
                // a local / module binding spelled like a lowered builtin: CPython calls the binding (#491)
                ExprKind::Name(n)
                    if self.strict && is_str_kernel_builtin(n) && !self.sigs.contains_key(n) =>
                {
                    return refuse(
                        f,
                        format!("a call of `{n}`, which this module / function rebinds (the builtin is not lowered)"),
                    );
                }
                _ => {
                    for a in args {
                        if self.ty(a)?.stringy() {
                            return refuse(f, "a str argument to a builtin (int() / float() / str() of a str are not compiled yet)");
                        }
                    }
                    K::Other
                }
            },
            ExprKind::Subscript { value, index, .. } => {
                let vk = self.ty(value)?;
                if let ExprKind::Slice { lower, upper, step } = &index.kind {
                    if vk == K::Str {
                        for b in [lower, upper, step].into_iter().flatten() {
                            let bk = self.ty(b)?;
                            if !(bk.integral() || bk == K::NoneLit) {
                                return refuse(
                                    f,
                                    "a str slice bound that is not an int / bool / None",
                                );
                            }
                        }
                        return Ok(K::Str);
                    }
                    if vk.stringy() {
                        return refuse(f, "a slice of a list / tuple / `str | None`");
                    }
                    if self.strict {
                        return refuse(f, "a slice of a non-str value");
                    }
                    return Ok(K::Other);
                }
                let ik = self.ty(index)?;
                if self.strict
                    && !matches!(vk, K::Str | K::List | K::Tuple(_))
                    && super::is_negative_literal_index(index)
                {
                    // `check_expr` lets a negative literal index through in str mode; only a str
                    // index normalises it (the list / array lowering does not, #364)
                    return refuse(f, "a negative literal index into a non-str value");
                }
                match vk {
                    K::Str | K::List if ik.integral() => K::Str,
                    K::Tuple(n) => match literal_index(index) {
                        Some(i)
                            if (i >= 0 && (i as usize) < n)
                                || (i < 0 && i.unsigned_abs() as usize <= n) =>
                        {
                            K::Str
                        }
                        _ => return refuse(f, "a tuple index that is not an in-range int literal"),
                    },
                    K::Str | K::List => {
                        return refuse(f, "a str / list index that is not an int / bool")
                    }
                    K::OptStr | K::NoneLit => {
                        return refuse(f, "a subscript of a `str | None` value")
                    }
                    _ if ik.stringy() => {
                        return refuse(f, "a str key (a compiled kernel has no dict)")
                    }
                    _ => K::Other,
                }
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.truth(test)?;
                let (a, b) = (self.ty(body)?, self.ty(else_body)?);
                match (a, b) {
                    (K::Str, K::Str) => K::Str,
                    (x, y) if !x.stringy() && !y.stringy() => {
                        if x == y {
                            x
                        } else {
                            K::Other
                        }
                    }
                    (K::Str | K::OptStr | K::NoneLit, K::Str | K::OptStr | K::NoneLit)
                        if a != K::NoneLit || b != K::NoneLit =>
                    {
                        K::OptStr
                    }
                    _ => return refuse(f, "a conditional mixing a str and a non-str arm"),
                }
            }
            ExprKind::List(elts) => {
                let ks: Vec<K> = elts.iter().map(|x| self.ty(x)).collect::<Result<_, _>>()?;
                if ks.is_empty() || ks.iter().all(|k| *k == K::Str) {
                    // an empty display in a str kernel is a list[str] (its appends must be str)
                    if ks.is_empty() && !self.strict {
                        return Ok(K::Other);
                    }
                    K::List
                } else if ks.iter().any(|k| k.stringy()) {
                    return refuse(f, "a list display mixing str and non-str elements");
                } else {
                    K::Other
                }
            }
            ExprKind::Tuple(elts) => {
                let ks: Vec<K> = elts.iter().map(|x| self.ty(x)).collect::<Result<_, _>>()?;
                if !ks.is_empty() && ks.iter().all(|k| *k == K::Str) {
                    K::Tuple(ks.len())
                } else if self.strict || ks.iter().any(|k| k.stringy()) {
                    return refuse(f, "a tuple display that is not a non-empty tuple of str");
                } else {
                    K::Other
                }
            }
            ExprKind::ListComp { elt, generators } => {
                if !self.strict {
                    let _ = self.comprehension(elt, generators);
                    return Ok(K::Other);
                }
                self.comprehension(elt, generators)?
            }
            ExprKind::GeneratorExp { elt, generators } => {
                if !self.strict {
                    let _ = self.comprehension(elt, generators);
                    return Ok(K::Other);
                }
                return refuse(f, "a generator expression outside `str.join(...)`");
            }
            _ => {
                let mut bad = false;
                let mut err = None;
                pyths_syntax::walk::for_each_child_expr(e, &mut |c| {
                    if err.is_none() && !bad {
                        match self.ty(c) {
                            Ok(k) if k.stringy() => bad = true,
                            Ok(_) => {}
                            Err(x) => err = Some(x),
                        }
                    }
                });
                if let Some(x) = err {
                    return Err(x);
                }
                if bad {
                    return refuse(
                        f,
                        "a str value inside this expression form (a lambda / dict / set / slice / walrus)",
                    );
                }
                if self.strict && matches!(e.kind, ExprKind::Slice { .. }) {
                    return refuse(f, "a slice outside a str subscript");
                }
                K::Other
            }
        })
    }

    /// One comparison link `l op r` (a single comparison: chains of str values are refused).
    fn compare_link(&mut self, left: &Expr, op: BinOp, right: &Expr) -> Result<K, String> {
        let f = self.fname;
        let l = self.ty(left)?;
        let r = self.ty(right)?;
        if !l.stringy() && !r.stringy() {
            if self.strict && matches!(op, BinOp::In | BinOp::NotIn | BinOp::Is | BinOp::IsNot) {
                return refuse(f, format!("the operator {op:?} on non-str operands"));
            }
            return Ok(K::Bool);
        }
        let ok = match op {
            BinOp::Eq | BinOp::NotEq => {
                matches!(
                    (l, r),
                    (K::Str, K::Str) | (K::OptStr, K::Str) | (K::Str, K::OptStr)
                )
            }
            BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq => l == K::Str && r == K::Str,
            BinOp::In | BinOp::NotIn => l == K::Str && matches!(r, K::Str | K::List | K::Tuple(_)),
            BinOp::Is | BinOp::IsNot => matches!(l, K::Str | K::OptStr) && r == K::NoneLit,
            _ => false,
        };
        if !ok {
            return refuse(
                f,
                format!("the comparison {op:?} of a str operand of these kinds ({l:?}, {r:?})"),
            );
        }
        Ok(K::Bool)
    }

    fn bind(&mut self, name: &str, k: K) -> Result<(), String> {
        let f = self.fname;
        let k = if k == K::NoneLit { K::OptStr } else { k };
        // E9: the hidden local of the engine's `reversed` / `enumerate` rewrite holds a str and nothing else (a list's
        // live length is what CPython's iterators observe; the index loop would not)
        if name.starts_with(STR_ITER_SEQ) && k != K::Str && !self.faults.str_iter_seq_any_kind {
            return refuse(
                f,
                "`reversed()` / `enumerate()` of a value that is not a str",
            );
        }
        if self.params.contains(name) {
            let pk = self.env.get(name).copied().unwrap_or(K::Other);
            if (pk.stringy() || k.stringy()) && pk != k {
                return refuse(
                    f,
                    format!("the parameter `{name}` rebound to a value of another str kind"),
                );
            }
            return Ok(());
        }
        match self.env.get(name).copied() {
            Some(prev) if prev != k => {
                if prev.stringy() || k.stringy() {
                    // the empty display `[]` is a list[str]; nothing else changes kind
                    return refuse(
                        f,
                        format!("the local `{name}` holds values of two kinds ({prev:?}, {k:?})"),
                    );
                }
                // two number kinds: the numeric typer decides the local (not pre-declared)
                self.env.insert(name.to_string(), K::Other);
                Ok(())
            }
            _ => {
                self.env.insert(name.to_string(), k);
                Ok(())
            }
        }
    }

    fn stmts(&mut self, body: &[Stmt]) -> Result<(), String> {
        for s in body {
            self.stmt(s)?;
        }
        Ok(())
    }

    fn stmt(&mut self, s: &Stmt) -> Result<(), String> {
        let f = self.fname;
        match &s.kind {
            StmtKind::Assign { targets, value } => {
                let k = self.ty(value)?;
                for t in targets {
                    match &t.kind {
                        ExprKind::Name(n) => self.bind(n, k)?,
                        ExprKind::Tuple(elts) => {
                            let n = match k {
                                K::Tuple(n) => n,
                                _ if k.stringy() => {
                                    return refuse(
                                        f,
                                        "unpacking a str / list (its length is not static)",
                                    )
                                }
                                _ if self.strict => {
                                    return refuse(
                                        f,
                                        "a tuple-unpacking assignment of non-str values",
                                    )
                                }
                                _ => continue,
                            };
                            if n != elts.len() {
                                return refuse(
                                    f,
                                    "a tuple unpacking of the wrong arity (ValueError)",
                                );
                            }
                            for x in elts {
                                let ExprKind::Name(nm) = &x.kind else {
                                    return refuse(
                                        f,
                                        "a tuple-unpacking target that is not a plain name",
                                    );
                                };
                                self.bind(nm, K::Str)?;
                            }
                        }
                        _ if k.stringy() => {
                            return refuse(f, "a str stored into a container element")
                        }
                        // review r1 should-fix: a subscript store into a str / list[str] / tuple[str] (`xs[0] = 5`,
                        // `s[0] = 5`) is refused HERE by name (a str is immutable — CPython's TypeError cell; an
                        // in-kernel list / tuple element is not assignable in A4-O), not by the emit-time A2 net
                        ExprKind::Subscript { value, .. } if self.ty(value)?.stringy() => {
                            return refuse(
                                f,
                                "a subscript store into a str / list / tuple (`x[i] = v`)",
                            );
                        }
                        _ => {
                            self.ty(t)?;
                        }
                    }
                }
                Ok(())
            }
            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => {
                let ak = K::of(&resolve_return(annotation));
                let vk = match value {
                    Some(v) => self.ty(v)?,
                    None => ak,
                };
                if ak.stringy() || vk.stringy() {
                    if ak != K::Str || vk != K::Str {
                        return refuse(
                            f,
                            "an annotated str local whose annotation or value is not `str`",
                        );
                    }
                    if let ExprKind::Name(n) = &target.kind {
                        return self.bind(n, K::Str);
                    }
                    return refuse(f, "a str stored into a container element");
                }
                Ok(())
            }
            StmtKind::AugAssign { target, op, value } => {
                let (tk, vk) = (self.ty(target)?, self.ty(value)?);
                if tk.stringy() || vk.stringy() {
                    let ok = matches!(&target.kind, ExprKind::Name(_))
                        && *op == pyths_syntax::operators::AugAssignOp::Add
                        && tk == K::Str
                        && vk == K::Str;
                    if !ok {
                        return refuse(
                            f,
                            "an augmented assignment on a str other than `name += str`",
                        );
                    }
                }
                Ok(())
            }
            StmtKind::Return(v) => {
                let k = match v {
                    Some(e) => self.ty(e)?,
                    None => K::NoneLit,
                };
                let ok = match self.ret {
                    K::Str => k == K::Str,
                    K::OptStr => matches!(k, K::Str | K::OptStr | K::NoneLit),
                    _ => !k.stringy() || (v.is_none() && k == K::NoneLit),
                };
                if !ok {
                    return refuse(f, "a return whose str kind differs from the annotation");
                }
                Ok(())
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.truth(test)?;
                self.stmts(body)?;
                for (t, b) in elif_clauses {
                    self.truth(t)?;
                    self.stmts(b)?;
                }
                if let Some(b) = else_body {
                    self.stmts(b)?;
                }
                Ok(())
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                self.truth(test)?;
                self.stmts(body)?;
                if let Some(b) = else_body {
                    self.stmts(b)?;
                }
                Ok(())
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                let it = self.str_iterable(iter)?;
                if let ExprKind::Name(n) = &target.kind {
                    match it {
                        Some(_) => {
                            if self.str_loops.contains(n) {
                                return refuse(
                                    f,
                                    format!("a nested str `for` rebinding the loop target `{n}`"),
                                );
                            }
                            if self.params.contains(n) {
                                return refuse(
                                    f,
                                    format!("the parameter `{n}` as a str loop target"),
                                );
                            }
                            self.bind(n, K::Str)?;
                            self.str_loops.push(n.clone());
                        }
                        None => {
                            if self.env.get(n).is_some_and(|k| k.stringy()) {
                                return refuse(
                                    f,
                                    format!("the str local `{n}` rebound as a numeric loop target"),
                                );
                            }
                            let is_range = matches!(&iter.kind, ExprKind::Call { func, .. }
                                if matches!(&func.kind, ExprKind::Name(r) if r == "range" && self.is_builtin(r)));
                            if is_range && !self.params.contains(n) {
                                self.bind(n, K::Int)?;
                            }
                        }
                    }
                } else if it.is_some() {
                    return refuse(f, "a str `for` whose target is not a plain name");
                }
                let r = self.stmts(body);
                if it.is_some() {
                    self.str_loops.pop();
                }
                r?;
                if let Some(b) = else_body {
                    self.stmts(b)?;
                }
                Ok(())
            }
            StmtKind::Expr(e) => {
                // `xs.append(v)`: the one admitted list mutation (an expression statement)
                if let ExprKind::Call {
                    func, args, kwargs, ..
                } = &e.kind
                {
                    if let ExprKind::Attribute { value, attr, .. } = &func.kind {
                        if attr == "append" {
                            if let ExprKind::Name(n) = &value.kind {
                                if self.env.get(n) == Some(&K::List) {
                                    let [a] = args.as_slice() else {
                                        return refuse(f, "`append` with other than one argument");
                                    };
                                    if !kwargs.is_empty() || self.ty(a)? != K::Str {
                                        return refuse(f, "`append` of a value that is not a str");
                                    }
                                    return Ok(());
                                }
                            }
                        }
                    }
                }
                self.ty(e)?;
                Ok(())
            }
            StmtKind::Raise(exc, _) => {
                // A.4 A4-E (E-3c): AttributeError (code 10) is RAISED only by the engine's missing-slot str cells
                // (the `$pyths_` helpers, R-A4-22): a scalar str kernel's argument is always a str, so no admitted
                // form raises it there, and the scalar hosts' glue need not carry the code (R-A4-55). A user
                // `raise AttributeError` stays on the JS / CPython path; an `except AttributeError` is admitted.
                let names_attr = exc.as_ref().is_some_and(|e| {
                    let n = match &e.kind {
                        ExprKind::Call { func, .. } => func.as_ref(),
                        _ => e,
                    };
                    matches!(&n.kind, ExprKind::Name(x) if x == "AttributeError")
                });
                if names_attr && !self.fname.starts_with("$pyths_") {
                    return refuse(
                        f,
                        "a `raise AttributeError` in a string function (only the engine's missing-value cells \
                         raise it on the WASM path)",
                    );
                }
                // the message channel: a literal message is pooled as today; a computed str message
                // would need the view -> record copy (A4-E / ERR_KINDS)
                if let Some(Expr {
                    kind: ExprKind::Call { args, .. },
                    ..
                }) = exc
                {
                    for a in args {
                        if !matches!(a.kind, ExprKind::StringLiteral(_)) && self.ty(a)?.stringy() {
                            return refuse(f, "a computed str exception message");
                        }
                    }
                }
                Ok(())
            }
            StmtKind::Assert { test, .. } => self.truth(test),
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                if self.strict {
                    // A.4 A4-E (plan E-3b): try / except in a string function. A handler names builtin classes
                    // (a name or a tuple of names, checked by `check_body` against the kernel's admitted set) and
                    // binds no name (an exception object is not modelled); `finally` is not in the subset. The
                    // lowering is the shipped one (PLAN_445's dispatch layout; every str raise goes through the
                    // ONE raise primitive, which branches to the active try).
                    if finally_body.is_some() {
                        return refuse(f, "a `finally` clause in a string function");
                    }
                    if handlers.iter().any(|h| h.name.is_some()) {
                        return refuse(
                            f,
                            "an `except ... as <name>` handler in a string function (the exception object is \
                             not modelled)",
                        );
                    }
                    self.stmts(body)?;
                    for h in handlers {
                        if let Some(t) = &h.exc_type {
                            let names_only = match &t.kind {
                                ExprKind::Name(_) => true,
                                ExprKind::Tuple(ts) => {
                                    ts.iter().all(|x| matches!(x.kind, ExprKind::Name(_)))
                                }
                                _ => false,
                            };
                            if !names_only {
                                return refuse(
                                    f,
                                    "an `except` clause that is not a class name or a tuple of class names",
                                );
                            }
                        }
                        self.stmts(&h.body)?;
                    }
                    if let Some(b) = else_body {
                        self.stmts(b)?;
                    }
                    return Ok(());
                }
                // the automatic-routing scan only looks for a str value inside
                self.stmts(body)?;
                for h in handlers {
                    self.stmts(&h.body)?;
                }
                for b in [else_body, finally_body].into_iter().flatten() {
                    self.stmts(b)?;
                }
                Ok(())
            }
            StmtKind::Pass | StmtKind::Break | StmtKind::Continue => Ok(()),
            // every other statement kind is refused by `check_body` on its own
            _ => Ok(()),
        }
    }
}

/// A literal int index (`1`, `-2`), or `None`.
fn literal_index(e: &Expr) -> Option<i128> {
    match &e.kind {
        ExprKind::IntLiteral(v) => Some(*v),
        ExprKind::UnaryOp {
            op: UnaryOp::Neg,
            operand,
        } => match &operand.kind {
            ExprKind::IntLiteral(v) => Some(-*v),
            _ => None,
        },
        _ => None,
    }
}

// C0 lint: the eight inputs are the typer's independent admission context; bundling them into a struct
// here would touch every caller for no behaviour change, so the arity lint is allowed at this one site.
#[allow(clippy::too_many_arguments)]
fn new_typer<'a>(
    fname: &'a str,
    params: &[(String, Type)],
    ret: &Type,
    sigs: &'a HashMap<String, Sig>,
    globals: &'a HashSet<String>,
    faults: AdmissionFaults,
    strict: bool,
    fmt: fmt_admit::FmtEnv,
) -> Typer<'a> {
    Typer {
        fname,
        saw: false,
        saw_str: false,
        needs_codec: false,
        strict,
        ret: K::of(ret),
        env: params
            .iter()
            .map(|(n, ty)| (n.clone(), K::of(ty)))
            .collect(),
        sigs,
        globals,
        faults,
        str_loops: Vec::new(),
        params: params.iter().map(|(n, _)| n.clone()).collect(),
        comp_vars: HashSet::new(),
        fmt,
        ucd: BTreeSet::new(),
        parse: BTreeSet::new(),
    }
}

/// A comprehension variable whose name is also used OUTSIDE its comprehension (a parameter, a local, a read
/// after the comprehension: CPython's NameError / the outer binding), or rebound by a nested comprehension: the
/// codegen keeps one `str` local per comprehension-variable NAME, so such a body is refused, named.
fn comp_scope_problem(params: &[(String, Type)], body: &[Stmt]) -> Option<String> {
    fn scan(
        e: &Expr,
        bound: &mut Vec<String>,
        comp: &mut HashSet<String>,
        outside: &mut HashSet<String>,
        err: &mut Option<String>,
    ) {
        match &e.kind {
            ExprKind::ListComp { elt, generators } | ExprKind::GeneratorExp { elt, generators } => {
                for g in generators {
                    scan(&g.iter, bound, comp, outside, err);
                }
                let vars: Vec<String> = generators
                    .iter()
                    .filter_map(|g| match &g.target.kind {
                        ExprKind::Name(v) => Some(v.clone()),
                        _ => None,
                    })
                    .collect();
                for v in &vars {
                    if bound.contains(v) {
                        *err = Some(format!(
                            "a nested comprehension rebinding the variable `{v}`"
                        ));
                    }
                    comp.insert(v.clone());
                    bound.push(v.clone());
                }
                for g in generators {
                    for c in &g.ifs {
                        scan(c, bound, comp, outside, err);
                    }
                }
                scan(elt, bound, comp, outside, err);
                for _ in &vars {
                    bound.pop();
                }
            }
            ExprKind::Name(n) => {
                if !bound.contains(n) {
                    outside.insert(n.clone());
                }
            }
            _ => pyths_syntax::walk::for_each_child_expr(e, &mut |c| {
                scan(c, bound, comp, outside, err)
            }),
        }
    }
    let mut comp = HashSet::new();
    let mut outside: HashSet<String> = params.iter().map(|(n, _)| n.clone()).collect();
    let mut err = None;
    pyths_syntax::walk::walk_stmts(body, &mut |s| {
        pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| {
            scan(e, &mut Vec::new(), &mut comp, &mut outside, &mut err)
        });
    });
    if err.is_some() {
        return err;
    }
    let mut both: Vec<&String> = comp.intersection(&outside).collect();
    both.sort();
    both.first()
        .map(|v| format!("the comprehension variable `{v}` is also used outside its comprehension"))
}

/// The typed admission (A4-R + A4-O). `Ok(saw)` = every str form in the body is in the subset (the codegen lowers
/// each); `saw` = the body types a `str` / `str | None` / `list[str]` / `tuple[str]` value somewhere (a str kernel,
/// even with no str in its signature: a call of a string function). `Err` = the first form that is not in the
/// subset, named.
pub fn check(
    fname: &str,
    params: &[(String, Type)],
    ret: &Type,
    body: &[Stmt],
    sigs: &HashMap<String, Sig>,
    globals: &HashSet<String>,
    faults: AdmissionFaults,
) -> Result<bool, String> {
    check_typed(fname, params, ret, body, sigs, globals, faults).map(|r| r.saw)
}

/// What the typed admission found.
#[derive(Debug, Default)]
pub struct Typed {
    /// the body types a `str` kind somewhere
    pub saw: bool,
    /// every LOCAL's kind as the type the codegen pre-declares, sorted by name
    pub locals: Vec<(String, Type)>,
    /// MU3: the `pyths_ucd` entries the admitted forms read, sorted (empty for a non-UCD kernel)
    pub ucd: Vec<&'static str>,
    /// E2.2: some formatted field of the body needs the number-to-text codec, decided on its TYPED kind (a plain
    /// `str` field -- no spec, no conversion other than `!s` / `!r` -- formats without it)
    pub needs_codec: bool,
    /// E9: the codec parse entries the body calls (`int(s)` -> `parse_int`, `float(s)` -> `parse_float`), sorted
    pub parse: Vec<&'static str>,
}

/// `check`, plus the kind of every LOCAL of the body (not the parameters) as the type the codegen pre-declares
/// (O-3: `str`, `str | None`, `list[str]`, `tuple[str, ...]`, `int`, `bool`; a local of an undecided number kind is
/// left to the numeric typer), and the UCD entries the body reads.
pub fn check_typed(
    fname: &str,
    params: &[(String, Type)],
    ret: &Type,
    body: &[Stmt],
    sigs: &HashMap<String, Sig>,
    globals: &HashSet<String>,
    faults: AdmissionFaults,
) -> Result<Typed, String> {
    if let Some(why) = comp_scope_problem(params, body) {
        return refuse(fname, why);
    }
    let mut t = new_typer(
        fname,
        params,
        ret,
        sigs,
        globals,
        faults,
        true,
        fmt_admit::FmtEnv::build(params, body, sigs),
    );
    t.stmts(body)?;
    let mut locals: Vec<(String, Type)> = t
        .env
        .iter()
        .filter(|(n, _)| !t.params.contains(*n))
        .filter_map(|(n, k)| k.local_type().map(|ty| (n.clone(), ty)))
        .collect();
    for v in &t.comp_vars {
        if !locals.iter().any(|(n, _)| n == v) {
            locals.push((v.clone(), Type::Str));
        }
    }
    locals.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(Typed {
        saw: t.saw,
        locals,
        ucd: t.ucd.iter().copied().collect(),
        needs_codec: t.needs_codec,
        parse: t.parse.iter().copied().collect(),
    })
}

/// Does the body type a `str` / `str | None` VALUE anywhere (a literal, a str param or local, a call of
/// a string function)? The non-strict scan: nothing outside the str subset is refused, a `None` alone
/// is not a str. An explicit request is a str kernel (and takes the strict `check`) iff this or
/// `touches_str` holds; every other explicit function keeps today's admission byte for byte.
pub fn sees_str(
    fname: &str,
    params: &[(String, Type)],
    ret: &Type,
    body: &[Stmt],
    sigs: &HashMap<String, Sig>,
) -> bool {
    let no_globals = HashSet::new();
    let mut t = new_typer(
        fname,
        params,
        ret,
        sigs,
        &no_globals,
        AdmissionFaults::default(),
        false,
        fmt_admit::FmtEnv::default(),
    );
    let _ = t.stmts(body);
    t.saw
}

/// E2.2a (plan `PLAN_e2splice.md` rev. 3/4, the `str_body` fact): does the body, AS THE ENGINE WILL RUN IT, produce
/// or consume a `str` value? CPython 3.14.7 emits a str value only for a str constant loaded as an operand or
/// argument (`Python/codegen.c:codegen_visit_expr`, Constant_kind), a formatting step (`codegen_joined_str` /
/// `codegen_formatted_value`) and a call whose result is a str; never for a docstring or a bare string statement
/// (`codegen_function_body`, `codegen_stmt_expr`), an annotation, an attribute or keyword name, or an `isinstance`
/// target. So the decider is the typer's EVALUATION walk (it types exactly the expressions the body evaluates) over
/// the body seen through the no-op authority (`explicit_noop_view`), reporting a `str` / `str | None` value only.
/// The caller passes the body AFTER its row projection (a K2 field key is the host's lookup, not a kernel value) and
/// the parameters typed from the observed lanes. The fact is read only from a COMPLETE walk: a typer refusal stops
/// the walk, and a body the typer could not type to its end is not classified by the part it reached (`false`: the
/// kernel keeps the numeric admission, whose own walk names the first form it refuses).
pub fn body_builds_str(
    fname: &str,
    params: &[(String, Type)],
    ret: &Type,
    body: &[Stmt],
    sigs: &HashMap<String, Sig>,
) -> bool {
    body_builds_str_with(
        fname,
        params,
        ret,
        body,
        sigs,
        AdmissionFaults::default(),
        BodyStrMutant::None,
    )
}

/// The test-faults mutants of [`body_builds_str`]'s walk (the engine passes `None` outside a test-faults build).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BodyStrMutant {
    None,
    /// the typer's verdict dropped: a walk that stopped on a refused form answers with what it saw up to there
    PartialScan,
    /// the no-op view skipped: a docstring / bare string statement counts as a str value
    CountsDocstring,
    /// a list / tuple value counts as a str value (the typer's broader `saw`)
    CountsContainers,
}

/// [`body_builds_str`] under the admission's `faults` (the body is typed as the admission it routes to types it: a
/// test build's `ucd_arms_live` admits the U-4 arms here too), with a planted mutant (paired controls only).
#[allow(clippy::too_many_arguments)]
pub fn body_builds_str_with(
    fname: &str,
    params: &[(String, Type)],
    ret: &Type,
    body: &[Stmt],
    sigs: &HashMap<String, Sig>,
    faults: AdmissionFaults,
    mutant: BodyStrMutant,
) -> bool {
    let span = body
        .first()
        .map(|s| s.span)
        .unwrap_or_else(|| pyths_syntax::span::Span::new(0, 0));
    let wrapper = Module {
        body: vec![Stmt {
            kind: StmtKind::FuncDef {
                name: fname.to_string(),
                params: Vec::new(),
                body: body.to_vec(),
                decorator_list: vec![Expr::name("wasm", span)],
                return_type: None,
                is_async: false,
                source_name: None,
            },
            span,
        }],
        span,
    };
    let view = if mutant == BodyStrMutant::CountsDocstring {
        Cow::Borrowed(&wrapper)
    } else {
        explicit_noop_view(&wrapper)
    };
    let StmtKind::FuncDef { body: seen, .. } = &view.body[0].kind else {
        unreachable!("the wrapper is one def")
    };
    let no_globals = HashSet::new();
    let mut t = new_typer(
        fname,
        params,
        ret,
        sigs,
        &no_globals,
        faults,
        false,
        fmt_admit::FmtEnv::default(),
    );
    let complete = t.stmts(seen).is_ok() || mutant == BodyStrMutant::PartialScan;
    if mutant == BodyStrMutant::CountsContainers {
        return t.saw;
    }
    complete && t.saw_str
}

/// Automatic routing (R-A4-70): does the body type a `str` / `str | None` value anywhere? Under
/// automatic routing a literal or a str signature is refused earlier, so this catches the one
/// remaining way in, a call of an explicit string function. Such a function stays on the JS path.
pub fn auto_sees_str(
    fname: &str,
    params: &[(String, Type)],
    ret: &Type,
    body: &[Stmt],
    sigs: &HashMap<String, Sig>,
) -> bool {
    let no_globals = HashSet::new();
    let mut t = new_typer(
        fname,
        params,
        ret,
        sigs,
        &no_globals,
        AdmissionFaults::default(),
        false,
        fmt_admit::FmtEnv::default(),
    );
    // in this (non-strict) mode every typer error names a str-kinded form (a `None`-only error
    // never reaches here: `check_expr` refuses a `None` value under automatic routing first)
    let err = t.stmts(body).is_err();
    t.saw || err
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lone_surrogate_escape_spelling_is_detected() {
        assert!(literal_has_lone_surrogate("a\\ud800b"));
        assert!(literal_has_lone_surrogate("\\uDFFF"));
        assert!(literal_has_lone_surrogate("\\U0000d834"));
        assert!(!literal_has_lone_surrogate("\\u00e9"));
        assert!(!literal_has_lone_surrogate("é𝔸"));
        assert!(!literal_has_lone_surrogate("\\ud7ff"));
    }

    fn builds_str(src: &str, mutant: BodyStrMutant) -> bool {
        let module = pyths_parser::parse(src).expect("parse");
        let StmtKind::FuncDef { body, .. } = &module.body[0].kind else {
            panic!("one def")
        };
        body_builds_str_with(
            "k",
            &[("x".to_string(), Type::Int)],
            &Type::Int,
            body,
            &HashMap::new(),
            AdmissionFaults::default(),
            mutant,
        )
    }

    /// The fact is read from a complete typing only: a body the typer stops in is not classified by the string it
    /// passed on the way (a dict's str key, the argument of `float('inf')`); a body it types to the end is.
    #[test]
    fn test_body_builds_str_incomplete_typing_is_not_a_text_body() {
        for src in [
            "def k(x):\n    d = {\"a\": x}\n    return d[\"a\"]\n",
            "def k(x):\n    return min(x, float('inf'))\n",
            "def k(x):\n    s = \"a\"\n    return {s: x}[s]\n",
            "def k(x):\n    return len(\"a\" + x)\n",
        ] {
            assert!(!builds_str(src, BodyStrMutant::None), "{src}");
            // the paired control: with the typer's verdict dropped, the partial scan answers again
            assert!(builds_str(src, BodyStrMutant::PartialScan), "{src}");
        }
        for src in [
            "def k(x):\n    return len(\"ab\") + x\n",
            "def k(x):\n    s = \"ab\"\n    d = {1: x}\n    return d[1] + len(s)\n",
        ] {
            assert!(builds_str(src, BodyStrMutant::None), "{src}");
        }
        for src in [
            "def k(x):\n    \"doc\"\n    return x\n",
            "def k(x):\n    d = {1: x}\n    return d[1]\n",
        ] {
            assert!(!builds_str(src, BodyStrMutant::None), "{src}");
            assert!(!builds_str(src, BodyStrMutant::PartialScan), "{src}");
        }
    }
}
