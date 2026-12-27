//! Spine 2.7a (plan `plans/PLAN_spine_2_7a.md` §1.2/§1.3): the ONE walk that decides a kernel's
//! write-back set. `escape_free(fn)` and `written_params(fn)` are the two PROJECTIONS of this walk
//! (`ListParamAnalysis::verdict` and `::written`); `written` is produced by the target walk's ONE
//! accept arm and by nothing else.
//!
//! * P = the parameters whose RESOLVED type (the `resolve_param_type` authority `analyze_module`
//!   uses for `WasmFuncInfo.params`) is a list or an `Array` — decided by `is_writeback_domain_type`, the
//!   ONE predicate in the `wasm_analysis` owner span (#600), never re-spelled here — never annotation text.
//! * `verdict = Ok(())` iff no `p ∈ P` appears as a VALUE outside the four admitted read shapes:
//!   (R1) `p[i]`, `i` not a `Slice`; (R2) `for v in p:`; (R3) `x in p` / `x not in p` with `p` the RIGHT
//!   operand; (R4) `p` a direct argument of a READ-ONLY BUILTIN (`READ_ONLY_BUILTINS`, the Rust copy of
//!   the Python `_READ_ONLY_BUILTINS`, drift-tested) whose name is not shadowed (module binding #491 or a
//!   local binder). Every other use is an ESCAPE with a named `EscapeClass`.
//! * The walk is POSITIONAL: every `StmtKind` / `ExprKind` is matched exhaustively with NO wildcard arm,
//!   so a new AST variant is a compile error here, never a silent narrowing. A kind in
//!   `UNANALYSED_KINDS` is refused (`Unanalysed`) BEFORE its arm runs — the walk consults the constant,
//!   so editing it is a walk edit (the r3 build obligation; the admitted-kind witness test binds it).
//! * Rust is deliberately STRICTER than the Python check (RS-1 resolved types, RS-2 shadowed read-only
//!   builtins, RS-3 closure capture); the strictness is DECLARED in `tests/fixtures/rs_declaration.json`
//!   and gated both ways by (G-b), never derived from a verdict.

use std::collections::{BTreeSet, HashMap, HashSet};

use pyths_syntax::ast::{
    Comprehension, DictItem, Expr, ExprKind, FStringPart, Param, Stmt, StmtKind,
};
use pyths_syntax::operators::BinOp;
use pyths_types::types::Type;

use super::{
    is_writeback_domain_type, local_binding_names, resolve_param_type, stmt_kind_name,
    ShadowBinding,
};

/// The Rust copy of `pythscribe/runtime/__init__.py::_READ_ONLY_BUILTINS` (sorted). A drift test
/// (`tests/list_params_2_7a.rs::read_only_builtins_equal_the_python_set`) reads the Python source and
/// asserts set equality, both directions.
pub const READ_ONLY_BUILTINS: &[&str] = &[
    "abs",
    "all",
    "any",
    "bool",
    "enumerate",
    "float",
    "int",
    "isinstance",
    "iter",
    "len",
    "list",
    "max",
    "min",
    "print",
    "range",
    "reversed",
    "sorted",
    "str",
    "sum",
    "tuple",
    "zip",
];

/// The AST kinds the walk does NOT reason about: a node of one of these kinds is `Unanalysed` (an
/// escape, so the row is conservative). Every member is a kind `check_body` REJECTS unconditionally
/// (the `check_stmt` wildcard), so on the eligible domain this set is never reached — asserted by the
/// admitted-kind witness test (`ADMITTED_KINDS` is computed from `check_body` by behaviour, and
/// `UNANALYSED_KINDS ∩ ADMITTED_KINDS = ∅`). `ImportSideEffect` is pyths-only syntax (no Python oracle
/// exists for it); `ClassDef`/`With`/`Match` bind names through forms the analysis does not model.
pub const UNANALYSED_KINDS: &[&str] = &["ClassDef", "ImportSideEffect", "Match", "With"];

/// The class of an escape (the `mutates_reason` prefix and the (G-b) comparison key).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum EscapeClass {
    /// `tmp = p`, `p or q`, `p if c else q`, a bare expression statement, a `while p:` test, ...
    Alias,
    /// any binder target that names `p` (assign / aug / ann / for / walrus / except / del / def / import /
    /// global), incl. inside a tuple/list/starred target.
    Rebind,
    /// `return p` / `yield p` (or `p` flowing into the returned value).
    Return,
    /// `p` a direct argument of a non-read-only call (user fn, method, lambda, `math.*`), or a kwarg.
    CallArg,
    /// `p` an element of a list/tuple/set/dict literal or a comprehension element (`box = [p]`).
    ContainerStore,
    /// `p` flowing into a loop iterable other than `for v in p:` (`for t in [p]:`).
    IterAlias,
    /// `p[a:b]` anywhere, or a slice-assignment target (`p[a:b] = ...`).
    Slice,
    /// any attribute access on `p` (`p.append(x)`, `p.sort()`, `a.shape`).
    Attribute,
    /// a binder target reaching `p` other than as a subscript chain rooted at `p`'s own name
    /// (`[p][0][0] = v`), or an index expression carrying `p`.
    BoxedTarget,
    /// `p` in a comparison other than the right operand of `in` / `not in` (`p == q`, `p in q`).
    ListCompare,
    /// `del p[i]` (length change).
    Del,
    /// `p` passed to a read-only builtin whose name is shadowed (RS-2).
    Shadowed,
    /// `p` referenced inside a nested `def` / `lambda` (RS-3).
    Capture,
    /// a node of a kind in `UNANALYSED_KINDS`.
    Unanalysed,
    /// the `mutates_every_list_param` compiler fault (g).
    Fault,
}

impl EscapeClass {
    pub fn as_str(self) -> &'static str {
        match self {
            EscapeClass::Alias => "Alias",
            EscapeClass::Rebind => "Rebind",
            EscapeClass::Return => "Return",
            EscapeClass::CallArg => "CallArg",
            EscapeClass::ContainerStore => "ContainerStore",
            EscapeClass::IterAlias => "IterAlias",
            EscapeClass::Slice => "Slice",
            EscapeClass::Attribute => "Attribute",
            EscapeClass::BoxedTarget => "BoxedTarget",
            EscapeClass::ListCompare => "ListCompare",
            EscapeClass::Del => "Del",
            EscapeClass::Shadowed => "Shadowed",
            EscapeClass::Capture => "Capture",
            EscapeClass::Unanalysed => "Unanalysed",
            EscapeClass::Fault => "Fault",
        }
    }
}

/// Why a kernel is not escape-free: the class, the parameter (or the unanalysed kind), and a detail.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EscapeReason {
    pub class: EscapeClass,
    /// the escaping parameter's name; for `Unanalysed` the AST kind name; for `Fault` the fault name.
    pub subject: String,
}

impl std::fmt::Display for EscapeReason {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self.class {
            EscapeClass::Unanalysed => write!(f, "Unanalysed: the kernel contains a `{}` node the write-back analysis does not reason about", self.subject),
            EscapeClass::Fault => write!(f, "Fault: test fault `{}`", self.subject),
            c => write!(f, "{}: list parameter `{}` escapes ({})", c.as_str(), self.subject, describe(c)),
        }
    }
}

fn describe(c: EscapeClass) -> &'static str {
    match c {
        EscapeClass::Alias => "it flows into a value the write-back cannot see",
        EscapeClass::Rebind => "it is rebound inside the kernel",
        EscapeClass::Return => "it is returned or yielded",
        EscapeClass::CallArg => "it is passed to a call that may mutate it",
        EscapeClass::ContainerStore => "it is stored into a container",
        EscapeClass::IterAlias => "it flows into a loop iterable",
        EscapeClass::Slice => "it is sliced or slice-assigned",
        EscapeClass::Attribute => "an attribute or method of it is used",
        EscapeClass::BoxedTarget => {
            "an assignment target reaches it other than as its own subscript chain"
        }
        EscapeClass::ListCompare => "it is compared as a list",
        EscapeClass::Del => "`del` changes its length",
        EscapeClass::Shadowed => "it is passed to a read-only builtin whose name is shadowed",
        EscapeClass::Capture => "it is captured by a nested def or lambda",
        EscapeClass::Unanalysed | EscapeClass::Fault => "",
    }
}

/// The analysis output: ONE walk, two projections, plus the tracked index set.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ListParamAnalysis {
    /// `escape_free(fn)`: `Ok(())` iff no tracked param escapes.
    pub verdict: Result<(), EscapeReason>,
    /// `written_params(fn)`: indices of tracked params written through the target walk's accept arm.
    pub written: BTreeSet<usize>,
    /// `all_idx`: indices of the params whose resolved type is `List`/`Array`.
    pub all_idx: BTreeSet<usize>,
}

/// The compiler mutants (g)(h)(k)(l) of the closed spec's validation, as PLAIN DATA passed down into
/// the walk (§5 B2: `pyths_hir` cannot read the `test_faults` registry). `Default` (all false) is the
/// only value a shipped binary ever builds: the ONE non-default constructor outside tests is the
/// `#[cfg(feature = "test-faults")]` adapter `pyths_codegen_wasm::test_faults::mutates_faults()` —
/// pinned by the `mutates_faults_constructor_lint` test.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct MutatesFaults {
    /// (g) `mutates_every_list_param`: the verdict is forced `Err(Fault)` (a never-narrowing emitter).
    pub every_list_param: bool,
    /// (k) `mutates_narrow_trusted`: the verdict is forced `Ok` ("trust the narrowing").
    pub narrow_trusted: bool,
    /// (l) `mutates_immediate_base`: a target chain records its IMMEDIATE base (`p[i][j]` writes nothing).
    pub immediate_base: bool,
    /// (h) `mutates_misses_augassign`: `AugAssign` targets are not recorded as written.
    pub misses_augassign: bool,
    /// #601 plant: the element-shape authority is ignored (every element is trusted immutable,
    /// main's R1-R4), so a read that exposes a mutable element is admitted. Test-only: the
    /// `pyths_hir` soundness corpus uses it as its paired negative control.
    pub element_reads_trusted: bool,
}

/// #601: what an element read of a tracked parameter reaches, decided from the parameter's
/// annotation. CPython (`Objects/listobject.c::list_subscript` / `list_item`, `listiter_next`,
/// `list_contains`) hands out the element OBJECT itself (a new reference, never a copy), so a
/// read is a pure value read only when the element cannot be mutated through that reference.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ElementShape {
    /// a deep-immutable value (`int`, `float`, `bool`, `str`, `bytes`, `complex`, `None`, and
    /// tuples / frozensets / unions of those): an alias of it cannot mutate the caller's data
    Imm,
    /// a list whose elements have the inner shape
    List(Box<ElementShape>),
    /// an `Array[dtype, n]` with `n` dimensions left: a bare row (`a[i]` of a 2-D array) is a view
    Array(u32),
    /// anything not proven: an element read may alias a mutable object
    Opaque,
}

impl ElementShape {
    /// The shape after one index link; `width` is the number of indices the link carries (a tuple
    /// index `a[i, j]` carries two). An index into an immutable value yields an immutable value.
    fn index(&self, width: u32) -> ElementShape {
        match self {
            ElementShape::Imm => ElementShape::Imm,
            ElementShape::List(e) => (**e).clone(),
            ElementShape::Array(n) if *n > width => ElementShape::Array(n - width),
            ElementShape::Array(_) => ElementShape::Imm,
            ElementShape::Opaque => ElementShape::Opaque,
        }
    }

    fn join(a: ElementShape, b: ElementShape) -> ElementShape {
        match (a, b) {
            (ElementShape::Imm, ElementShape::Imm) => ElementShape::Imm,
            (ElementShape::List(x), ElementShape::List(y)) => {
                ElementShape::List(Box::new(ElementShape::join(*x, *y)))
            }
            (ElementShape::Array(n), ElementShape::Array(m)) if n == m => ElementShape::Array(n),
            _ => ElementShape::Opaque,
        }
    }

    /// `true` iff reading ONE element (iteration, membership, a builtin's element access) can only
    /// produce a deep-immutable value.
    fn elements_immutable(&self) -> bool {
        self.index(1) == ElementShape::Imm
    }
}

/// Builtin element type names (a module binding of one of them makes the annotation unprovable).
const IMM_BUILTINS: &[&str] = &["int", "float", "bool", "str", "bytes", "complex"];

/// The annotation-level names whose expected module binding is an import (`from typing import
/// List`, `from pythscribe import Array`); any OTHER module binding of them is unprovable.
const IMPORTED_HEADS: &[&str] = &[
    "List",
    "Tuple",
    "Optional",
    "Union",
    "FrozenSet",
    "Array",
    "typing",
];

/// #601: the element shape of a tracked parameter's annotation. Syntactic and conservative:
/// anything it does not recognise is `Opaque`.
pub fn element_shape(ann: &Expr, shadow: &HashMap<String, (usize, ShadowBinding)>) -> ElementShape {
    let mut shadowed = false;
    pyths_syntax::walk::walk_expr(ann, &mut |x| {
        if let ExprKind::Name(n) = &x.kind {
            if let Some((_, b)) = shadow.get(n) {
                let imported = matches!(b, ShadowBinding::Other("import"));
                shadowed |= !(IMPORTED_HEADS.contains(&n.as_str()) && imported);
            }
        }
    });
    if shadowed {
        return ElementShape::Opaque;
    }
    shape_of(ann, true)
}

/// The head name of an annotation (`list`, `typing.List` -> `List`, `builtins.int` -> `int`).
fn head_name(e: &Expr) -> Option<&str> {
    match &e.kind {
        ExprKind::Name(n) => Some(n.as_str()),
        ExprKind::Attribute { value, attr, .. } => match &value.kind {
            ExprKind::Name(m) if m == "typing" || m == "builtins" => Some(attr.as_str()),
            _ => None,
        },
        _ => None,
    }
}

fn is_none_ann(e: &Expr) -> bool {
    matches!(&e.kind, ExprKind::NoneLiteral) || head_name(e) == Some("None")
}

/// The members of a union annotation (`A | B`, `Optional[A]`, `Union[A, B]`), or `None`.
fn union_members(e: &Expr) -> Option<Vec<&Expr>> {
    match &e.kind {
        ExprKind::BinOp {
            left,
            op: BinOp::BitOr,
            right,
        } => {
            let mut v = union_members(left).unwrap_or_else(|| vec![left.as_ref()]);
            v.extend(union_members(right).unwrap_or_else(|| vec![right.as_ref()]));
            Some(v)
        }
        ExprKind::Subscript { value, index, .. } => match head_name(value) {
            Some("Optional") => Some(vec![index.as_ref()]),
            Some("Union") => Some(match &index.kind {
                ExprKind::Tuple(elts) => elts.iter().collect(),
                _ => vec![index.as_ref()],
            }),
            _ => None,
        },
        _ => None,
    }
}

/// `true` iff every value the annotation admits is deep-immutable.
fn deep_immutable(e: &Expr) -> bool {
    if is_none_ann(e) {
        return true;
    }
    if let Some(ms) = union_members(e) {
        return ms.into_iter().all(deep_immutable);
    }
    match &e.kind {
        ExprKind::Name(_) | ExprKind::Attribute { .. } => {
            head_name(e).is_some_and(|n| IMM_BUILTINS.contains(&n))
        }
        ExprKind::Subscript { value, index, .. } => match head_name(value) {
            Some("tuple" | "Tuple") => match &index.kind {
                // `tuple[()]`: the empty tuple
                ExprKind::Tuple(elts) if elts.is_empty() => true,
                // `tuple[X, ...]`: any number of X
                ExprKind::Tuple(elts)
                    if elts.len() == 2
                        && matches!(&elts[1].kind, ExprKind::Name(n) if n == "...") =>
                {
                    deep_immutable(&elts[0])
                }
                ExprKind::Tuple(elts) => elts.iter().all(deep_immutable),
                _ => deep_immutable(index),
            },
            Some("frozenset" | "FrozenSet") => deep_immutable(index),
            _ => false,
        },
        _ => false,
    }
}

/// The shape of an annotation; `top` is the parameter level, where a `None` union member is a
/// caller passing `None` (no element exists) rather than an element value.
fn shape_of(e: &Expr, top: bool) -> ElementShape {
    if deep_immutable(e) {
        return ElementShape::Imm;
    }
    if let Some(ms) = union_members(e) {
        let mut it = ms.into_iter().filter(|m| !(top && is_none_ann(m)));
        let Some(first) = it.next() else {
            return ElementShape::Opaque;
        };
        return it.fold(shape_of(first, top), |acc, m| {
            ElementShape::join(acc, shape_of(m, top))
        });
    }
    match &e.kind {
        ExprKind::Name(_) | ExprKind::Attribute { .. } => match head_name(e) {
            Some("list" | "List") => ElementShape::List(Box::new(ElementShape::Opaque)),
            _ => ElementShape::Opaque,
        },
        ExprKind::Subscript { value, index, .. } => match head_name(value) {
            Some("list" | "List") => ElementShape::List(Box::new(shape_of(index, false))),
            Some("Array") => match &index.kind {
                ExprKind::Tuple(elts) if elts.len() == 2 => match &elts[1].kind {
                    ExprKind::IntLiteral(n) if *n >= 1 => {
                        u32::try_from(*n).map_or(ElementShape::Opaque, ElementShape::Array)
                    }
                    _ => ElementShape::Opaque,
                },
                // `Array[dtype]`: one dimension (the `resolve_type` default)
                ExprKind::Name(_) | ExprKind::Attribute { .. } => ElementShape::Array(1),
                _ => ElementShape::Opaque,
            },
            _ => ElementShape::Opaque,
        },
        _ => ElementShape::Opaque,
    }
}

/// The ONE param-type resolution (`analyze_module`'s `WasmFuncInfo.params`), exposed so the rows and
/// the analysis read one P.
pub fn resolved_params(
    params: &[Param],
    shadow: &HashMap<String, (usize, ShadowBinding)>,
) -> Vec<(String, Type)> {
    params
        .iter()
        .map(|p| {
            (
                p.name.clone(),
                p.annotation
                    .as_ref()
                    .map(|a| resolve_param_type(a, shadow))
                    .unwrap_or(Type::Any),
            )
        })
        .collect()
}

/// THE public analysis (default faults). `params`/`body` are the kernel `def`'s; `shadow` is the
/// module's `WasmAnalysis::shadow_bindings` (`final_module_bindings`).
pub fn analyse_list_params(
    params: &[Param],
    body: &[Stmt],
    shadow: &HashMap<String, (usize, ShadowBinding)>,
) -> ListParamAnalysis {
    analyse_list_params_with_faults(params, body, shadow, MutatesFaults::default())
}

/// The fault-injectable variant: for the feature-gated adapter in `pyths_codegen_wasm` and the M-A
/// controls ONLY (`mutates_faults_constructor_lint`).
#[doc(hidden)]
pub fn analyse_list_params_with_faults(
    params: &[Param],
    body: &[Stmt],
    shadow: &HashMap<String, (usize, ShadowBinding)>,
    faults: MutatesFaults,
) -> ListParamAnalysis {
    analyse_inner(params, body, shadow, faults, UNANALYSED_KINDS)
}

/// The walk with an explicit unanalysed set (the production set is `UNANALYSED_KINDS`; the admitted-
/// kind witness test's negative control passes an EXTENDED set to prove the test reaches the walk).
pub(crate) fn analyse_inner(
    params: &[Param],
    body: &[Stmt],
    shadow: &HashMap<String, (usize, ShadowBinding)>,
    faults: MutatesFaults,
    unanalysed: &[&str],
) -> ListParamAnalysis {
    let typed = resolved_params(params, shadow);
    let mut p: HashMap<String, usize> = HashMap::new();
    let mut all_idx = BTreeSet::new();
    for (i, ((name, ty), param)) in typed.iter().zip(params).enumerate() {
        if is_writeback_domain_type(ty)
            || param.annotation.as_deref().is_some_and(mentions_sequence)
        {
            p.insert(name.clone(), i);
            all_idx.insert(i);
        }
    }
    if p.is_empty() {
        // no tracked param: nothing can escape, nothing is written (and no fault applies: a kernel with
        // no list/Array param has `[]`/null — the §1.3 invariant the faulted rows must also satisfy).
        return ListParamAnalysis {
            verdict: Ok(()),
            written: BTreeSet::new(),
            all_idx,
        };
    }
    let arrays: HashSet<String> = typed
        .iter()
        .filter(|(n, ty)| p.contains_key(n) && matches!(ty, Type::Array(..)))
        .map(|(n, _)| n.clone())
        .collect();
    let shapes: HashMap<String, ElementShape> = params
        .iter()
        .filter(|param| p.contains_key(&param.name))
        .map(|param| {
            let shape = match (&param.annotation, faults.element_reads_trusted) {
                (_, true) => ElementShape::Imm,
                (Some(a), false) => element_shape(a, shadow),
                (None, false) => ElementShape::Opaque,
            };
            (param.name.clone(), shape)
        })
        .collect();
    let mut w = Walk {
        p,
        shapes,
        arrays,
        shadow,
        locals: local_binding_names(params, body),
        unanalysed,
        faults,
        first: None,
        written: BTreeSet::new(),
    };
    w.stmts(body);
    let mut verdict = match w.first {
        None => Ok(()),
        Some(r) => Err(r),
    };
    if faults.every_list_param {
        verdict = Err(EscapeReason {
            class: EscapeClass::Fault,
            subject: "mutates_every_list_param".into(),
        });
    } else if faults.narrow_trusted {
        verdict = Ok(());
    }
    ListParamAnalysis {
        verdict,
        written: w.written,
        all_idx,
    }
}

/// Over-tracking guard (S5, `all_idx ⊇` every list/Array lane any host could see): an annotation that
/// MENTIONS `list` / `List` / `Array` anywhere (`list[str] | None`, `Optional[List[int]]`, an
/// `Array[...]` whose dtype the compiler refuses, an `Array` the module rebinds) is tracked too. Such a
/// param never crosses as a buffer (the function is not eligible), so tracking it only ever makes the
/// verdict MORE conservative; without it the Python copy (which tracks by the `list[`/`Array[` text)
/// could refuse a kernel the Rust walk narrows ((G-a) RED on the corpus: `ids: list[str] | None`).
fn mentions_sequence(ann: &Expr) -> bool {
    let mut hit = false;
    pyths_syntax::walk::walk_expr(ann, &mut |x| {
        // #601: the qualified spelling `typing.List[...]` names the same list type
        if let Some(n) = head_name(x) {
            hit |= matches!(n, "list" | "List" | "Array");
        }
    });
    hit
}

/// The exhaustive (no wildcard) name of an expression kind.
pub fn expr_kind_name(kind: &ExprKind) -> &'static str {
    match kind {
        ExprKind::IntLiteral(_) => "IntLiteral",
        ExprKind::BigIntLiteral(_) => "BigIntLiteral",
        ExprKind::FloatLiteral(_) => "FloatLiteral",
        ExprKind::ImagLiteral(_) => "ImagLiteral",
        ExprKind::StringLiteral(_) => "StringLiteral",
        ExprKind::BytesLiteral(_) => "BytesLiteral",
        ExprKind::FString { .. } => "FString",
        ExprKind::BoolLiteral(_) => "BoolLiteral",
        ExprKind::NoneLiteral => "NoneLiteral",
        ExprKind::Name(_) => "Name",
        ExprKind::BinOp { .. } => "BinOp",
        ExprKind::UnaryOp { .. } => "UnaryOp",
        ExprKind::Compare { .. } => "Compare",
        ExprKind::Call { .. } => "Call",
        ExprKind::Attribute { .. } => "Attribute",
        ExprKind::Subscript { .. } => "Subscript",
        ExprKind::Slice { .. } => "Slice",
        ExprKind::List(_) => "List",
        ExprKind::Tuple(_) => "Tuple",
        ExprKind::Dict { .. } => "Dict",
        ExprKind::Set(_) => "Set",
        ExprKind::ListComp { .. } => "ListComp",
        ExprKind::DictComp { .. } => "DictComp",
        ExprKind::SetComp { .. } => "SetComp",
        ExprKind::GeneratorExp { .. } => "GeneratorExp",
        ExprKind::Lambda { .. } => "Lambda",
        ExprKind::IfExpr { .. } => "IfExpr",
        ExprKind::Starred(_) => "Starred",
        ExprKind::Await(_) => "Await",
        ExprKind::Yield(_) => "Yield",
        ExprKind::YieldFrom(_) => "YieldFrom",
        ExprKind::NamedExpr { .. } => "NamedExpr",
    }
}

/// The exhaustive (no wildcard) name of a statement kind (the `check_body` diagnostics table).
pub fn stmt_kind_name_of(kind: &StmtKind) -> &'static str {
    stmt_kind_name(kind)
}

struct Walk<'a> {
    p: HashMap<String, usize>,
    /// #601: each tracked param's element shape (`element_shape`), the ONE authority the four
    /// admitted read shapes (R1-R4) consult before admitting a read that hands out an element.
    shapes: HashMap<String, ElementShape>,
    /// #493b Mb1a: the tracked params whose resolved type is `Array[...]` -- their `.shape` / `.ndim`
    /// reads are HEADER reads (the D.28 FORM `p.shape[k]`), not attribute escapes.
    arrays: HashSet<String>,
    shadow: &'a HashMap<String, (usize, ShadowBinding)>,
    locals: HashSet<String>,
    unanalysed: &'a [&'a str],
    faults: MutatesFaults,
    first: Option<EscapeReason>,
    written: BTreeSet<usize>,
}

impl Walk<'_> {
    fn esc(&mut self, class: EscapeClass, subject: &str) {
        if self.first.is_none() {
            self.first = Some(EscapeReason {
                class,
                subject: subject.to_string(),
            });
        }
    }

    fn tracked<'e>(&self, e: &'e Expr) -> Option<&'e str> {
        match &e.kind {
            ExprKind::Name(n) if self.p.contains_key(n) => Some(n.as_str()),
            _ => None,
        }
    }

    fn is_p_name(&self, n: &str) -> bool {
        self.p.contains_key(n)
    }

    /// #601: `true` iff reading ONE element of tracked param `n` may hand out a mutable object.
    fn elements_exposed(&self, n: &str) -> bool {
        !self.shapes[n].elements_immutable()
    }

    /// #601: `true` iff the subscript chain `n[links[0]][links[1]]...` evaluates to a reference
    /// that may alias mutable data of `n`. An index link moves one level down
    /// (`list_subscript` returns the element object); a slice link of a LIST below the root
    /// is a fresh shallow copy (`list_slice`), harmless when its elements are deep-immutable; a
    /// slice of an `Array` is a view of the caller's buffer.
    fn chain_exposes(&self, n: &str, links: &[&Expr]) -> bool {
        let mut shape = self.shapes[n].clone();
        let mut fresh = false;
        for (k, ix) in links.iter().enumerate() {
            let slice = match &ix.kind {
                ExprKind::Slice { .. } => true,
                ExprKind::Tuple(elts) => elts
                    .iter()
                    .any(|e| matches!(e.kind, ExprKind::Slice { .. })),
                _ => false,
            };
            if slice {
                fresh = k > 0 && matches!(shape, ElementShape::List(_));
            } else {
                let width = match &ix.kind {
                    ExprKind::Tuple(elts) => elts.len().max(1) as u32,
                    _ => 1,
                };
                shape = shape.index(width);
                fresh = false;
            }
        }
        !(shape == ElementShape::Imm || (fresh && shape.elements_immutable()))
    }

    /// `true` iff the kind is unanalysed (and records the escape): consulted BEFORE every arm.
    fn refuse_kind(&mut self, kind: &'static str) -> bool {
        if self.unanalysed.contains(&kind) {
            self.esc(EscapeClass::Unanalysed, kind);
            true
        } else {
            false
        }
    }

    fn stmts(&mut self, body: &[Stmt]) {
        for s in body {
            self.stmt(s);
        }
    }

    /// A DIRECT child that is a bare tracked name escapes with `direct`; anything else is a value.
    fn operand(&mut self, e: &Expr, direct: EscapeClass, ctx: EscapeClass) {
        if let Some(n) = self.tracked(e) {
            let n = n.to_string();
            self.esc(direct, &n);
            return;
        }
        self.value(e, ctx);
    }

    fn opt_value(&mut self, e: &Option<Box<Expr>>, ctx: EscapeClass) {
        if let Some(x) = e {
            self.value(x, ctx);
        }
    }

    /// An index expression (a `Tuple` index is the 2-D `a[i, j]` form: its elements are indices).
    fn index(&mut self, ix: &Expr, ctx: EscapeClass) {
        if self.refuse_kind(expr_kind_name(&ix.kind)) {
            return;
        }
        if let ExprKind::Tuple(elts) = &ix.kind {
            for e in elts {
                self.value(e, ctx);
            }
        } else {
            self.value(ix, ctx);
        }
    }

    fn comps(&mut self, generators: &[Comprehension], ctx: EscapeClass) {
        for g in generators {
            // (R2) admits ONLY the `for` STATEMENT's bare iterable: a comprehension over `p` builds a
            // value from it, and the Python copy refuses it (its value walk does not admit the
            // comprehension iterable) — the Rust walk may not be laxer ((G-a) on the corpus).
            self.operand(&g.iter, EscapeClass::IterAlias, EscapeClass::IterAlias);
            self.target(&g.target, false);
            for c in &g.ifs {
                self.value(c, ctx);
            }
        }
    }

    /// The VALUE walk: a bare tracked name reached here escapes with `ctx` (the position class).
    fn value(&mut self, e: &Expr, ctx: EscapeClass) {
        if self.refuse_kind(expr_kind_name(&e.kind)) {
            return;
        }
        match &e.kind {
            ExprKind::IntLiteral(_)
            | ExprKind::BigIntLiteral(_)
            | ExprKind::FloatLiteral(_)
            | ExprKind::ImagLiteral(_)
            | ExprKind::StringLiteral(_)
            | ExprKind::BytesLiteral(_)
            | ExprKind::BoolLiteral(_)
            | ExprKind::NoneLiteral => {}
            ExprKind::FString { parts } => {
                for part in parts {
                    match part {
                        FStringPart::Literal(_) => {}
                        FStringPart::Expr(x) => self.value(x, ctx),
                    }
                }
            }
            ExprKind::Name(n) => {
                if self.is_p_name(n) {
                    let n = n.clone();
                    self.esc(ctx, &n);
                }
            }
            ExprKind::BinOp { left, right, .. } => {
                self.value(left, ctx);
                self.value(right, ctx);
            }
            ExprKind::UnaryOp { operand, .. } => self.value(operand, ctx),
            ExprKind::Compare { left, comparisons } => {
                self.operand(left, EscapeClass::ListCompare, ctx);
                for (op, c) in comparisons {
                    // (R3) `x in p` / `x not in p`: the RIGHT operand of a membership test is an
                    // element-wise read; every other list operand is a list-to-list compare (m1.5 r7).
                    if matches!(op, BinOp::In | BinOp::NotIn) {
                        if let Some(n) = self.tracked(c).map(str::to_string) {
                            // #601: `list_contains` compares the needle with each element object
                            // (`PyObject_RichCompare`): a user `__eq__` receives a mutable element
                            if self.elements_exposed(&n) {
                                self.esc(EscapeClass::Alias, &n);
                            }
                            continue;
                        }
                    }
                    self.operand(c, EscapeClass::ListCompare, ctx);
                }
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                let ro = match &func.kind {
                    ExprKind::Name(n) if READ_ONLY_BUILTINS.contains(&n.as_str()) => {
                        Some(n.clone())
                    }
                    _ => None,
                };
                let shadowed = ro
                    .as_ref()
                    .is_some_and(|n| self.shadow.contains_key(n) || self.locals.contains(n));
                for a in args {
                    match (&ro, self.tracked(a)) {
                        // (R4) a direct argument of an UNSHADOWED read-only builtin; #601: every one
                        // but `len`/`bool` (length only: `list_length`) reads the elements
                        (Some(f), Some(n)) if !shadowed => {
                            if !matches!(f.as_str(), "len" | "bool") && self.elements_exposed(n) {
                                let n = n.to_string();
                                self.esc(EscapeClass::Alias, &n);
                            }
                        }
                        // RS-2: the same call shape, but the name is a user binding
                        (Some(_), Some(n)) => {
                            let n = n.to_string();
                            self.esc(EscapeClass::Shadowed, &n);
                        }
                        _ => self.operand(a, EscapeClass::CallArg, ctx),
                    }
                }
                for k in kwargs {
                    self.operand(&k.value, EscapeClass::CallArg, ctx);
                }
                self.value(func, ctx);
            }
            ExprKind::Attribute { value, attr, .. } => {
                // #493b Mb1a (the spine 2.7a M-D exception retired with the frozen arm): `p.shape` /
                // `p.ndim` on an ARRAY param reads the buffer HEADER -- the D.28 FORM `p.shape[k]` --
                // and never writes or aliases the param, so the row narrows to the params actually
                // written. Every other attribute (a method, a non-array param) is the escape it was.
                // Mirrored in the Python copy (`pythscribe.runtime.unsupported_list_use::flows_out`).
                let header_read = matches!(attr.as_str(), "shape" | "ndim")
                    && self.tracked(value).is_some_and(|n| self.arrays.contains(n));
                if !header_read {
                    self.operand(value, EscapeClass::Attribute, ctx);
                }
            }
            ExprKind::Subscript { value, index, .. } => {
                // the whole subscript chain `root[i0][i1]...`, root-outward
                let mut links: Vec<&Expr> = vec![index];
                let mut root: &Expr = value;
                while let ExprKind::Subscript { value, index, .. } = &root.kind {
                    links.push(index);
                    root = value;
                }
                links.reverse();
                match self.tracked(root).map(str::to_string) {
                    Some(n) => {
                        // (R1) `p[i]...`; a SLICE of the param itself is a new list value — an escape
                        if matches!(links[0].kind, ExprKind::Slice { .. }) {
                            self.esc(EscapeClass::Slice, &n);
                        }
                        let exposes = self.chain_exposes(&n, &links);
                        for ix in links {
                            self.index(ix, ctx);
                        }
                        // #601: the chain's value is a reference to an element of `p`; unless it is
                        // deep-immutable, a write through it mutates the caller's data unseen
                        if exposes {
                            self.esc(EscapeClass::Alias, &n);
                        }
                    }
                    None => {
                        self.value(value, ctx);
                        self.index(index, ctx);
                    }
                }
            }
            ExprKind::Slice { lower, upper, step } => {
                self.opt_value(lower, ctx);
                self.opt_value(upper, ctx);
                self.opt_value(step, ctx);
            }
            ExprKind::List(elts) | ExprKind::Tuple(elts) | ExprKind::Set(elts) => {
                // `for t in [p]:` binds `t` to the list itself: iteration aliasing, not a plain store
                let direct = if ctx == EscapeClass::IterAlias {
                    EscapeClass::IterAlias
                } else {
                    EscapeClass::ContainerStore
                };
                for x in elts {
                    self.operand(x, direct, ctx);
                }
            }
            ExprKind::Dict { items } => {
                for it in items {
                    match it {
                        DictItem::KeyValue { key, value } => {
                            self.operand(key, EscapeClass::ContainerStore, ctx);
                            self.operand(value, EscapeClass::ContainerStore, ctx);
                        }
                        DictItem::Spread(x) => self.operand(x, EscapeClass::ContainerStore, ctx),
                    }
                }
            }
            ExprKind::ListComp { elt, generators }
            | ExprKind::SetComp { elt, generators }
            | ExprKind::GeneratorExp { elt, generators } => {
                self.comps(generators, ctx);
                self.operand(elt, EscapeClass::ContainerStore, ctx);
            }
            ExprKind::DictComp {
                key,
                value,
                generators,
            } => {
                self.comps(generators, ctx);
                self.operand(key, EscapeClass::ContainerStore, ctx);
                self.operand(value, EscapeClass::ContainerStore, ctx);
            }
            ExprKind::Lambda { params, body } => {
                // RS-3: ANY reference to a tracked name inside a lambda (its defaults included).
                if let Some(n) = self
                    .params_mention(params)
                    .or_else(|| self.expr_mention(body))
                {
                    self.esc(EscapeClass::Capture, &n);
                }
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.value(test, ctx);
                self.value(body, ctx);
                self.value(else_body, ctx);
            }
            ExprKind::Starred(x) => self.value(x, ctx),
            ExprKind::Await(x) => self.value(x, ctx),
            ExprKind::Yield(x) => self.opt_value(x, EscapeClass::Return),
            ExprKind::YieldFrom(x) => self.value(x, EscapeClass::Return),
            ExprKind::NamedExpr { target, value } => {
                self.value(value, EscapeClass::Alias);
                self.target(target, false);
            }
        }
    }

    /// The TARGET walk. Its ONE accept arm: a subscript chain rooted at a tracked param's own name
    /// (`p[i]`, `p[i][j]`, through tuple/list/starred targets) — the ONLY producer of `written`.
    fn target(&mut self, t: &Expr, aug: bool) {
        if self.refuse_kind(expr_kind_name(&t.kind)) {
            return;
        }
        match &t.kind {
            ExprKind::Name(n) => {
                if self.is_p_name(n) {
                    let n = n.clone();
                    self.esc(EscapeClass::Rebind, &n);
                }
            }
            ExprKind::Tuple(elts) | ExprKind::List(elts) => {
                for x in elts {
                    self.target(x, aug);
                }
            }
            ExprKind::Starred(x) => self.target(x, aug),
            ExprKind::Subscript { .. } => {
                let mut indices: Vec<&Expr> = Vec::new();
                let mut cur = t;
                while let ExprKind::Subscript { value, index, .. } = &cur.kind {
                    indices.push(index);
                    cur = value;
                }
                match self.tracked(cur).map(str::to_string) {
                    Some(n) => {
                        // a SLICE at ANY link of the chain: `p[a:b] = ...` may change its length, and
                        // `p[a:b][i] = ...` writes a COPY (CPython leaves `p` unchanged) -- both `Slice`
                        if indices
                            .iter()
                            .any(|ix| matches!(ix.kind, ExprKind::Slice { .. }))
                        {
                            self.esc(EscapeClass::Slice, &n);
                        }
                        for ix in indices {
                            self.index(ix, EscapeClass::BoxedTarget);
                        }
                        // ---- THE ACCEPT ARM ----
                        let depth = {
                            let mut d = 0;
                            let mut c = t;
                            while let ExprKind::Subscript { value, .. } = &c.kind {
                                d += 1;
                                c = value;
                            }
                            d
                        };
                        let skip = (aug && self.faults.misses_augassign)
                            || (self.faults.immediate_base && depth > 1);
                        if !skip {
                            self.written.insert(self.p[&n]);
                        }
                    }
                    None => {
                        // a target that reaches a param any other way is a boxed alias
                        if let Some(n) = self.expr_mention(t) {
                            self.esc(EscapeClass::BoxedTarget, &n);
                        }
                        self.value(t, EscapeClass::BoxedTarget);
                    }
                }
            }
            ExprKind::Attribute { value, .. } => {
                self.operand(value, EscapeClass::Attribute, EscapeClass::BoxedTarget)
            }
            ExprKind::IntLiteral(_)
            | ExprKind::BigIntLiteral(_)
            | ExprKind::FloatLiteral(_)
            | ExprKind::ImagLiteral(_)
            | ExprKind::StringLiteral(_)
            | ExprKind::BytesLiteral(_)
            | ExprKind::FString { .. }
            | ExprKind::BoolLiteral(_)
            | ExprKind::NoneLiteral
            | ExprKind::BinOp { .. }
            | ExprKind::UnaryOp { .. }
            | ExprKind::Compare { .. }
            | ExprKind::Call { .. }
            | ExprKind::Slice { .. }
            | ExprKind::Dict { .. }
            | ExprKind::Set(_)
            | ExprKind::ListComp { .. }
            | ExprKind::DictComp { .. }
            | ExprKind::SetComp { .. }
            | ExprKind::GeneratorExp { .. }
            | ExprKind::Lambda { .. }
            | ExprKind::IfExpr { .. }
            | ExprKind::Await(_)
            | ExprKind::Yield(_)
            | ExprKind::YieldFrom(_)
            | ExprKind::NamedExpr { .. } => {
                // not a valid binder target in Python; any tracked name in it is a boxed reach
                if let Some(n) = self.expr_mention(t) {
                    self.esc(EscapeClass::BoxedTarget, &n);
                }
                self.value(t, EscapeClass::BoxedTarget);
            }
        }
    }

    fn stmt(&mut self, s: &Stmt) {
        if self.refuse_kind(stmt_kind_name(&s.kind)) {
            return;
        }
        match &s.kind {
            StmtKind::Expr(e) => self.value(e, EscapeClass::Alias),
            StmtKind::Assign { targets, value } => {
                self.value(value, EscapeClass::Alias);
                for t in targets {
                    self.target(t, false);
                }
            }
            StmtKind::AugAssign { target, value, .. } => {
                // `p += ...` rebinds the whole name (an escape); `p[i] += v` is a WRITE
                self.target(target, true);
                self.value(value, EscapeClass::Alias);
            }
            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => {
                if let Some(v) = value {
                    self.value(v, EscapeClass::Alias);
                }
                self.value(annotation, EscapeClass::Alias);
                // `p[i]: int` (no value) fires the accept arm: an OVER-report kept deliberately (the
                // Python copy counts it too; over-reporting is sound) — SPOT `ann_only -> [0]`.
                self.target(target, false);
            }
            StmtKind::FuncDef {
                name,
                params,
                body,
                decorator_list,
                return_type,
                ..
            } => {
                if self.is_p_name(name) {
                    let n = name.clone();
                    self.esc(EscapeClass::Rebind, &n);
                } else if let Some(n) = self
                    .params_mention(params)
                    .or_else(|| decorator_list.iter().find_map(|d| self.expr_mention(d)))
                    .or_else(|| return_type.as_ref().and_then(|r| self.expr_mention(r)))
                    .or_else(|| self.body_mention(body))
                {
                    self.esc(EscapeClass::Capture, &n);
                }
            }
            StmtKind::ClassDef { .. } | StmtKind::ImportSideEffect(_) => {
                // members of UNANALYSED_KINDS: refused above while the constant lists them; if an edit
                // removes one, refusing here keeps the walk conservative (never a silent narrowing).
                self.esc(EscapeClass::Unanalysed, stmt_kind_name(&s.kind));
            }
            StmtKind::Return(v) => {
                if let Some(v) = v {
                    self.value(v, EscapeClass::Return);
                }
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.value(test, EscapeClass::Alias);
                self.stmts(body);
                for (t, b) in elif_clauses {
                    self.value(t, EscapeClass::Alias);
                    self.stmts(b);
                }
                if let Some(b) = else_body {
                    self.stmts(b);
                }
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                self.value(test, EscapeClass::Alias);
                self.stmts(body);
                if let Some(b) = else_body {
                    self.stmts(b);
                }
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                match self.tracked(iter).map(str::to_string) {
                    None => self.value(iter, EscapeClass::IterAlias),
                    // (R2) `for v in p:` admits the bare name; #601: `listiter_next` binds `v` to
                    // the element object itself
                    Some(n) => {
                        if self.elements_exposed(&n) {
                            self.esc(EscapeClass::Alias, &n);
                        }
                    }
                }
                self.target(target, false);
                self.stmts(body);
                if let Some(b) = else_body {
                    self.stmts(b);
                }
            }
            StmtKind::Break | StmtKind::Continue | StmtKind::Pass => {}
            StmtKind::Import { names } => {
                for a in names {
                    let bound = a
                        .alias
                        .clone()
                        .unwrap_or_else(|| a.name.split('.').next().unwrap_or("").to_string());
                    if self.is_p_name(&bound) {
                        self.esc(EscapeClass::Rebind, &bound);
                    }
                }
            }
            StmtKind::ImportFrom { names, .. } => {
                for a in names {
                    let bound = a.alias.clone().unwrap_or_else(|| a.name.clone());
                    if bound == "*" || self.is_p_name(&bound) {
                        // a star import may bind any name: conservative
                        let subject = self.p.keys().min().cloned().unwrap_or_default();
                        let subject = if bound == "*" { subject } else { bound };
                        self.esc(EscapeClass::Rebind, &subject);
                    }
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                self.stmts(body);
                for h in handlers {
                    if let Some(t) = &h.exc_type {
                        self.value(t, EscapeClass::Alias);
                    }
                    if let Some(n) = &h.name {
                        if self.is_p_name(n) {
                            let n = n.clone();
                            self.esc(EscapeClass::Rebind, &n);
                        }
                    }
                    self.stmts(&h.body);
                }
                if let Some(b) = else_body {
                    self.stmts(b);
                }
                if let Some(b) = finally_body {
                    self.stmts(b);
                }
            }
            StmtKind::Raise(exc, cause) => {
                if let Some(e) = exc {
                    self.value(e, EscapeClass::Alias);
                }
                if let Some(e) = cause {
                    self.value(e, EscapeClass::Alias);
                }
            }
            StmtKind::Assert { test, msg } => {
                self.value(test, EscapeClass::Alias);
                if let Some(m) = msg {
                    self.value(m, EscapeClass::Alias);
                }
            }
            StmtKind::Global(names) | StmtKind::Nonlocal(names) => {
                if let Some(n) = names.iter().find(|n| self.is_p_name(n)) {
                    let n = n.clone();
                    self.esc(EscapeClass::Rebind, &n);
                }
            }
            StmtKind::Del(targets) => {
                for t in targets {
                    let mut cur = t;
                    while let ExprKind::Subscript { value, .. } = &cur.kind {
                        cur = value;
                    }
                    match (self.tracked(cur).map(str::to_string), &t.kind) {
                        (Some(n), ExprKind::Name(_)) => self.esc(EscapeClass::Rebind, &n),
                        (Some(n), _) => self.esc(EscapeClass::Del, &n),
                        (None, _) => {
                            if let Some(n) = self.expr_mention(t) {
                                self.esc(EscapeClass::BoxedTarget, &n);
                            }
                            self.value(t, EscapeClass::BoxedTarget);
                        }
                    }
                }
            }
            StmtKind::With { .. } | StmtKind::Match { .. } => {
                self.esc(EscapeClass::Unanalysed, stmt_kind_name(&s.kind));
            }
        }
    }

    // ---- mention scans (RS-3 capture, boxed reach): ANY occurrence of a tracked NAME ----

    fn expr_mention(&self, e: &Expr) -> Option<String> {
        let mut hit: Option<String> = None;
        pyths_syntax::walk::walk_expr(e, &mut |x| {
            if hit.is_none() {
                if let ExprKind::Name(n) = &x.kind {
                    if self.p.contains_key(n) {
                        hit = Some(n.clone());
                    }
                }
                if let ExprKind::Lambda { params, .. } = &x.kind {
                    if let Some(n) = params.iter().find(|p| self.p.contains_key(&p.name)) {
                        hit = Some(n.name.clone());
                    }
                }
            }
        });
        hit
    }

    fn params_mention(&self, params: &[Param]) -> Option<String> {
        for p in params {
            if self.p.contains_key(&p.name) {
                return Some(p.name.clone());
            }
            for e in p.default.iter().chain(p.annotation.as_deref()) {
                if let Some(n) = self.expr_mention(e) {
                    return Some(n);
                }
            }
        }
        None
    }

    /// Every expression of every statement at ANY depth, nested def/class bodies included.
    fn body_mention(&self, body: &[Stmt]) -> Option<String> {
        for s in body {
            if let Some(n) = self.stmt_mention(s) {
                return Some(n);
            }
        }
        None
    }

    fn stmt_mention(&self, s: &Stmt) -> Option<String> {
        let mut hit: Option<String> = None;
        pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| {
            if hit.is_none() {
                hit = self.expr_mention(e);
            }
        });
        if hit.is_some() {
            return hit;
        }
        let names: Vec<&String> = match &s.kind {
            StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => ns.iter().collect(),
            StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => vec![name],
            _ => vec![],
        };
        if let Some(n) = names.into_iter().find(|n| self.p.contains_key(*n)) {
            return Some(n.clone());
        }
        match &s.kind {
            StmtKind::FuncDef {
                params,
                body,
                return_type,
                ..
            } => self
                .params_mention(params)
                .or_else(|| return_type.as_ref().and_then(|r| self.expr_mention(r)))
                .or_else(|| self.body_mention(body)),
            StmtKind::ClassDef { body, .. } => self.body_mention(body),
            StmtKind::Try { handlers, .. } => {
                if let Some(h) = handlers
                    .iter()
                    .find(|h| h.name.as_ref().is_some_and(|n| self.p.contains_key(n)))
                {
                    return h.name.clone();
                }
                self.child_bodies_mention(s)
            }
            _ => self.child_bodies_mention(s),
        }
    }

    fn child_bodies_mention(&self, s: &Stmt) -> Option<String> {
        let mut hit: Option<String> = None;
        pyths_syntax::walk::for_each_child_body(s, &mut |b| {
            if hit.is_none() {
                hit = self.body_mention(b);
            }
        });
        hit
    }
}

/// Spine 2.7a §1.3: the conservative composition, built ONLY through `MutatesRow::new`, whose
/// invariants are RELEASE `assert!`s (never `debug_assert!`). M-B's `ExportRow::new` takes a
/// `MutatesRow`, so every emitted row passes these asserts by construction.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MutatesRow {
    /// sorted, unique indices the host must write back.
    pub mutates: Vec<usize>,
    /// `None` iff the kernel is escape-free (the row was narrowed by a proof).
    pub mutates_reason: Option<String>,
}

impl MutatesRow {
    /// `mutates = verdict Ok => written ∩ all_idx, Err => all_idx`;
    /// `mutates_reason = Ok => None, Err(r) => r.to_string()`.
    pub fn compose(a: &ListParamAnalysis) -> MutatesRow {
        match &a.verdict {
            Ok(()) => MutatesRow::new(
                &a.all_idx,
                &a.written,
                a.written.intersection(&a.all_idx).copied().collect(),
                None,
            ),
            Err(r) => MutatesRow::new(
                &a.all_idx,
                &a.written,
                a.all_idx.iter().copied().collect(),
                Some(r.to_string()),
            ),
        }
    }

    /// THE one constructor. Panics (in release builds too) on any §1.3 invariant violation.
    pub fn new(
        all_idx: &BTreeSet<usize>,
        written: &BTreeSet<usize>,
        mutates: Vec<usize>,
        mutates_reason: Option<String>,
    ) -> MutatesRow {
        assert!(
            mutates.windows(2).all(|w| w[0] < w[1]),
            "MutatesRow invariant: `mutates` must be sorted and unique, got {:?}",
            mutates
        );
        let m: BTreeSet<usize> = mutates.iter().copied().collect();
        assert!(
            m.is_subset(all_idx),
            "MutatesRow invariant: mutates {:?} ⊄ the list/Array params {:?}",
            mutates,
            all_idx
        );
        assert!(
            written.is_subset(&m),
            "MutatesRow invariant: written {:?} ⊄ mutates {:?}",
            written,
            mutates
        );
        match &mutates_reason {
            Some(_) => assert!(
                &m == all_idx,
                "MutatesRow invariant: a row with a mutates_reason must write back EVERY list/Array param \
                 ({:?}), got {:?}",
                all_idx,
                mutates
            ),
            None => assert!(
                &m == written,
                "MutatesRow invariant: a narrowed row (mutates_reason null) must equal written {:?}, got {:?}",
                written,
                mutates
            ),
        }
        if all_idx.is_empty() {
            assert!(
                mutates.is_empty() && mutates_reason.is_none(),
                "MutatesRow invariant: a kernel with no list/Array param has `[]`/null"
            );
        }
        MutatesRow {
            mutates,
            mutates_reason,
        }
    }
}

#[cfg(test)]
mod witness_tests {
    //! The RS-4 premise as a test (plan §1.2 + the r3 build obligation): `ADMITTED_KINDS` is COMPUTED by
    //! behaviour — one witness kernel per `StmtKind` / `ExprKind` variant, each run through `check_body`
    //! (the admission authority) — and (i) `UNANALYSED_KINDS ∩ ADMITTED_KINDS = ∅`, (ii) every admitted
    //! witness gets `Ok(())` from the walk (each witness is escape-free and references a list param, so
    //! the walk reaches every node). The witness set must cover EVERY variant named in
    //! `pyths_syntax/src/ast.rs` (a new variant without a witness is RED here, and a compile error in
    //! the walk's wildcard-free matches).
    use super::*;
    use crate::wasm_analysis::{check_body, final_module_bindings, WASM_BUILTIN_EXCEPTIONS};
    use std::collections::BTreeMap;

    const HEAD: &str = "import math\ndef k(p: list[int], q: list[float], n: int) -> int:\n";

    /// (kind, body lines AFTER the head; the trailer `return p[0]` is appended to every witness).
    const STMT_WITNESSES: &[(&str, &str)] = &[
        ("Expr", "abs(p[0])"),
        ("Assign", "x = p[0]"),
        ("AugAssign", "p[0] += 1"),
        ("FuncDef", "def g() -> int:\n        return 1"),
        ("ClassDef", "class C:\n        pass"),
        ("Return", "return p[1]"),
        ("If", "if p[0] > 0:\n        x = 1"),
        ("While", "while n > 0:\n        n -= 1"),
        ("For", "for i in range(n):\n        p[i] = 0"),
        ("Break", "for i in range(n):\n        break"),
        ("Continue", "for i in range(n):\n        continue"),
        ("Pass", "pass"),
        ("Import", "import os"),
        ("ImportSideEffect", "import \"./x.css\""),
        ("ImportFrom", "from math import sqrt"),
        (
            "Try",
            "try:\n        x = p[0]\n    except IndexError:\n        x = 0",
        ),
        ("Raise", "if p[0] < 0:\n        raise ValueError"),
        ("Assert", "assert p[0] >= 0"),
        ("Global", "global G"),
        ("Nonlocal", "nonlocal z"),
        ("Del", "x = 1\n    del x"),
        ("With", "with ctx:\n        pass"),
        ("AnnAssign", "x: int = p[0]"),
        ("Match", "match n:\n        case 1:\n            pass"),
    ];

    const EXPR_WITNESSES: &[(&str, &str)] = &[
        ("IntLiteral", "x = 1"),
        // I3: a literal wider than i128 (refused by WASM admission: never an admitted kind)
        (
            "BigIntLiteral",
            "x = 1393796574908163946345982392040522594123776",
        ),
        ("FloatLiteral", "y = 1.5"),
        ("ImagLiteral", "x = 2j"),
        ("StringLiteral", "x = \"a\""),
        ("BytesLiteral", "x = b\"a\""),
        ("FString", "x = f\"{n}\""),
        ("BoolLiteral", "x = True"),
        ("NoneLiteral", "x: None"),
        ("Name", "x = n"),
        ("BinOp", "x = n + 1"),
        ("UnaryOp", "x = -n"),
        ("Compare", "x = p[0] < p[1]"),
        ("Call", "x = abs(n)"),
        ("Attribute", "y = math.pi"),
        ("Subscript", "x = p[0]"),
        ("Slice", "x = p[0:1]"),
        ("List", "w = [0] * n"),
        ("Tuple", "x = p[0, 1]"),
        ("Dict", "x = {1: 2}"),
        ("Set", "x = {1}"),
        ("ListComp", "x = [i for i in range(n)]"),
        ("DictComp", "x = {i: i for i in range(n)}"),
        ("SetComp", "x = {i for i in range(n)}"),
        ("GeneratorExp", "x = sum(i for i in range(n))"),
        ("Lambda", "f = lambda: 1"),
        ("IfExpr", "x = 1 if n else 2"),
        ("Starred", "x = abs(*r)"),
        ("Await", "x = await n"),
        ("Yield", "x = yield n"),
        ("YieldFrom", "x = yield from n"),
        ("NamedExpr", "x = (y := n)"),
    ];

    /// The variant names of `pub enum <name>` in `pyths_syntax/src/ast.rs` (the source of truth).
    fn variants(enum_name: &str) -> BTreeSet<String> {
        let src = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../pyths_syntax/src/ast.rs"),
        )
        .unwrap();
        let at = src.find(&format!("pub enum {enum_name} {{")).unwrap();
        let body = &src[at..at + src[at..].find("\n}").unwrap()];
        body.lines()
            .skip(1)
            .filter(|l| l.starts_with("    ") && !l.starts_with("     "))
            .map(str::trim)
            .filter(|l| l.chars().next().is_some_and(|c| c.is_ascii_uppercase()))
            .map(|l| {
                l.split(|c: char| !c.is_ascii_alphanumeric() && c != '_')
                    .next()
                    .unwrap()
                    .to_string()
            })
            .collect()
    }

    struct Witness {
        kind: &'static str,
        module: pyths_syntax::ast::Module,
    }

    fn build(kind: &'static str, lines: &str) -> Witness {
        let src = format!("{HEAD}    {lines}\n    return p[0]\n");
        let module = match pyths_parser::parse(&src) {
            Ok(m) => m,
            // `import "<asset>"` is pyths syntax the parser may admit at module scope only: build the
            // function body by surgery so the variant still has a witness
            Err(_) if kind == "ImportSideEffect" => {
                let mut m =
                    pyths_parser::parse(&format!("{HEAD}    pass\n    return p[0]\n")).unwrap();
                if let StmtKind::FuncDef { body, .. } = &mut m.body[1].kind {
                    let sp = body[0].span;
                    body[0] = Stmt::new(StmtKind::ImportSideEffect("./x.css".into()), sp);
                }
                m
            }
            Err(e) => panic!("witness {kind} does not parse: {e:?}\n{src}"),
        };
        Witness { kind, module }
    }

    fn func(w: &Witness) -> (&[Param], &[Stmt]) {
        match &w.module.body[1].kind {
            StmtKind::FuncDef { params, body, .. } => (params, body),
            _ => unreachable!(),
        }
    }

    /// Every kind name occurring anywhere in the witness body (exhaustive name functions).
    fn kinds_in(body: &[Stmt]) -> BTreeSet<&'static str> {
        fn ex(e: &Expr, out: &mut BTreeSet<&'static str>) {
            pyths_syntax::walk::walk_expr(e, &mut |x| {
                out.insert(expr_kind_name(&x.kind));
            });
        }
        fn stmt(s: &Stmt, out: &mut BTreeSet<&'static str>) {
            out.insert(stmt_kind_name(&s.kind));
            pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| ex(e, out));
            match &s.kind {
                StmtKind::AnnAssign { annotation, .. } => ex(annotation, out),
                StmtKind::For { iter, target, .. } => {
                    ex(iter, out);
                    ex(target, out);
                }
                StmtKind::While { test, .. } | StmtKind::If { test, .. } => ex(test, out),
                StmtKind::Return(Some(v)) => ex(v, out),
                _ => {}
            }
            pyths_syntax::walk::for_each_child_body(s, &mut |b| {
                for s in b {
                    stmt(s, out);
                }
            });
        }
        let mut out = BTreeSet::new();
        for s in body {
            stmt(s, &mut out);
        }
        out
    }

    fn witnesses() -> Vec<Witness> {
        STMT_WITNESSES
            .iter()
            .chain(EXPR_WITNESSES)
            .map(|(k, l)| build(k, l))
            .collect()
    }

    /// `ADMITTED_KINDS`, computed: the kinds whose witness `check_body` accepts.
    fn admitted_kinds(ws: &[Witness]) -> BTreeSet<&'static str> {
        let excs: Vec<String> = WASM_BUILTIN_EXCEPTIONS
            .iter()
            .map(|s| s.to_string())
            .collect();
        ws.iter()
            .filter(|w| check_body(func(w).1, &[], &excs).is_ok())
            .map(|w| w.kind)
            .collect()
    }

    /// The (ii) check under a given unanalysed set: admitted witnesses whose verdict is not `Ok`.
    fn admitted_not_ok(ws: &[Witness], unanalysed: &[&str]) -> BTreeMap<&'static str, String> {
        let admitted = admitted_kinds(ws);
        let mut bad = BTreeMap::new();
        for w in ws.iter().filter(|w| admitted.contains(w.kind)) {
            let shadow = final_module_bindings(&w.module);
            let (params, body) = func(w);
            let a = analyse_inner(params, body, &shadow, MutatesFaults::default(), unanalysed);
            if let Err(r) = a.verdict {
                bad.insert(w.kind, r.to_string());
            }
        }
        bad
    }

    #[test]
    fn witnesses_cover_every_ast_variant_and_contain_their_kind() {
        let ws = witnesses();
        let names: BTreeSet<String> = ws.iter().map(|w| w.kind.to_string()).collect();
        let mut all = variants("StmtKind");
        all.extend(variants("ExprKind"));
        assert_eq!(
            all.len(),
            24 + 32,
            "the ast.rs variant scanner drifted: {all:?}"
        );
        assert_eq!(
            names, all,
            "a StmtKind/ExprKind variant has no witness (or a stale one)"
        );
        for w in &ws {
            assert!(
                kinds_in(func(w).1).contains(w.kind),
                "witness for {} does not contain the kind",
                w.kind
            );
            assert!(
                func(w).0.iter().any(|p| p.name == "p"),
                "every witness references a list param"
            );
        }
    }

    #[test]
    fn unanalysed_kinds_are_disjoint_from_the_admitted_kinds() {
        let admitted = admitted_kinds(&witnesses());
        eprintln!("ADMITTED_KINDS = {admitted:?}");
        // the computed set is not vacuous: the core kernel kinds are admitted
        for k in [
            "Assign",
            "AugAssign",
            "For",
            "While",
            "If",
            "Try",
            "Subscript",
            "Call",
            "BinOp",
        ] {
            assert!(admitted.contains(k), "{k} must be admitted by check_body");
        }
        let both: Vec<&&str> = UNANALYSED_KINDS
            .iter()
            .filter(|k| admitted.contains(**k))
            .collect();
        assert!(
            both.is_empty(),
            "UNANALYSED_KINDS ∩ ADMITTED_KINDS = {both:?}"
        );
        // S1: each unanalysed witness is rejected by `check_stmt`'s WILDCARD arm specifically (the reason
        // names the kind) -- not admitted-by-absence for an unrelated reason in the witness body
        let excs: Vec<String> = WASM_BUILTIN_EXCEPTIONS
            .iter()
            .map(|s| s.to_string())
            .collect();
        let ws = witnesses();
        let mut seen = 0;
        for w in ws.iter().filter(|w| UNANALYSED_KINDS.contains(&w.kind)) {
            assert_eq!(
                check_body(func(w).1, &[], &excs),
                Err(format!("unsupported statement: {:?}", w.kind)),
                "the {} witness must be refused by check_stmt's wildcard arm, naming the kind",
                w.kind
            );
            seen += 1;
        }
        assert_eq!(
            seen,
            UNANALYSED_KINDS.len(),
            "every unanalysed kind has a witness"
        );
        // every unanalysed member really is an AST kind (no typo silently disabling the refusal)
        let mut all = variants("StmtKind");
        all.extend(variants("ExprKind"));
        for k in UNANALYSED_KINDS {
            assert!(all.contains(*k), "UNANALYSED_KINDS names a non-kind {k}");
        }
    }

    #[test]
    fn every_admitted_witness_is_escape_free() {
        let bad = admitted_not_ok(&witnesses(), UNANALYSED_KINDS);
        assert!(bad.is_empty(), "admitted witnesses refused: {bad:?}");
    }

    /// Paired negative control: `While` moved into the unanalysed set (the r2 witness edit) turns (ii)
    /// RED — the test reaches the walk's consult of the constant.
    #[test]
    fn control_while_moved_into_unanalysed_turns_the_witness_test_red() {
        let mut edited: Vec<&str> = UNANALYSED_KINDS.to_vec();
        edited.push("While");
        let bad = admitted_not_ok(&witnesses(), &edited);
        assert!(
            bad.get("While")
                .is_some_and(|r| r.starts_with("Unanalysed")),
            "moving While into UNANALYSED_KINDS must refuse the While witness: {bad:?}"
        );
        let mut edited: Vec<&str> = UNANALYSED_KINDS.to_vec();
        edited.push("Subscript");
        assert!(admitted_not_ok(&witnesses(), &edited).contains_key("Assign"));
    }

    /// The walk consults the constant: each member refuses its witness with `Unanalysed`.
    #[test]
    fn each_unanalysed_kind_refuses_its_witness() {
        for w in witnesses()
            .iter()
            .filter(|w| UNANALYSED_KINDS.contains(&w.kind))
        {
            let shadow = final_module_bindings(&w.module);
            let (params, body) = func(w);
            let a = analyse_list_params(params, body, &shadow);
            assert_eq!(
                a.verdict
                    .as_ref()
                    .err()
                    .map(|r| (r.class, r.subject.as_str())),
                Some((EscapeClass::Unanalysed, w.kind)),
                "{}",
                w.kind
            );
        }
    }
}
