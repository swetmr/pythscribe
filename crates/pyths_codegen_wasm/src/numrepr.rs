//! #493a A1 + A2 — `NumRepr`, `repr_of` (the ONE scalar typing engine, M0) and `bind` (the ONE
//! binding-site authority, M1).
//!
//! The scalar lattice `Bool | Int | Float | NonNum | Mixed` (open: #493b adds the element
//! reprs), the A2 join (every join of DISTINCT reprs is `Mixed`), the result-repr rules of
//! every scalar expression form, and the environment abstraction that lets the same engine
//! serve every typer the BASE compiler had (`expr_type`, the locals pre-scan, the lambda
//! scope typers). `compute_type(repr_of(e))` is the WASM value type of a non-`Mixed`,
//! non-`NonNum` expression; a `Mixed` value is admitted only in a truth test, where it lowers
//! to its truth value (i32); at a `NonNum` site the container arms of the BASE typer answer
//! (A1.4: "container arms kept").
//!
//! M1: A2 `bind(site, from, slot)` is Identity-or-Refuse at every binding site (no Convert
//! outcome), D2 refuses `return v` whose repr differs from the annotation, and the cells whose
//! CPython result repr differs from BASE's (W22–W24, `if`-expression `bool`/`bool`) answer
//! CPython's repr — the ones whose exact lowering is A3's (M3) are refused until then
//! (`m1_refused_cell`). Everywhere else `compute_type(repr_of(e)) == BASE expr_type(e)` (the
//! `numrepr_agreement` test, with the M1 cells exempt via `m1_delta_subtree`).
//!
//! This module is a CHILD of `emit` (`#[path]`), so it sees the emitter's private fields
//! (`user_def_names`, `math_aliases`, `func_info`) — the #491 shadow authority A1.8
//! consults before any builtin or math rule, exactly as `expr_type` and `emit_call` do.

use pyths_syntax::ast::{Expr, ExprKind};
use pyths_syntax::operators::{BinOp, UnaryOp};
use pyths_types::types::ArrayDtype;

use super::{math_function_arity, FuncContext, WasmEmitter};

use crate::types::{to_wasm_type, WasmType};

/// #493b (requirements §2): the NumPy ELEMENT dtypes, all distinct lattice points (NEP 50
/// strong–strong promotion), plus NumPy's strong boolean.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Dt {
    U8,
    I32,
    I64,
    F32,
    F64,
    Bool,
}

impl Dt {
    pub const ALL: [Dt; 6] = [Dt::U8, Dt::I32, Dt::I64, Dt::F32, Dt::F64, Dt::Bool];

    pub fn of_array_dtype(d: ArrayDtype) -> Dt {
        match d {
            ArrayDtype::Uint8 => Dt::U8,
            ArrayDtype::Int32 => Dt::I32,
            ArrayDtype::Int64 => Dt::I64,
            ArrayDtype::Float32 => Dt::F32,
            ArrayDtype::Float64 => Dt::F64,
        }
    }

    /// The NumPy dtype name (`numpy.<name>`): the lane-tag spelling (requirements §2, XU-4 (a)).
    pub fn numpy_name(self) -> &'static str {
        match self {
            Dt::U8 => "uint8",
            Dt::I32 => "int32",
            Dt::I64 => "int64",
            Dt::F32 => "float32",
            Dt::F64 => "float64",
            Dt::Bool => "bool",
        }
    }

    pub fn is_int(self) -> bool {
        matches!(self, Dt::U8 | Dt::I32 | Dt::I64)
    }
    pub fn is_float(self) -> bool {
        matches!(self, Dt::F32 | Dt::F64)
    }
}

/// #493b (requirements §2 "The agreement points"): the kind of an AGREEMENT value, one whose
/// CPython type depends on the dynamic path (a Python scalar on some paths, a 64-bit NumPy scalar
/// on others: `s = n; for ...: s = s + a[i]`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Ak {
    I64,
    F64,
    Bool,
}

impl Ak {
    pub const ALL: [Ak; 3] = [Ak::I64, Ak::F64, Ak::Bool];

    /// The Python view `P(k)`.
    pub fn python_view(self) -> NumRepr {
        match self {
            Ak::I64 => NumRepr::Int,
            Ak::F64 => NumRepr::Float,
            Ak::Bool => NumRepr::Bool,
        }
    }
    /// The NumPy view `N(k)`.
    pub fn numpy_view(self) -> NumRepr {
        match self {
            Ak::I64 => NumRepr::Np(Dt::I64),
            Ak::F64 => NumRepr::Np(Dt::F64),
            Ak::Bool => NumRepr::Np(Dt::Bool),
        }
    }
    /// The agreement kind a pair of views belongs to (`agreeOf`, requirements §2).
    pub fn of_views(a: NumRepr, b: NumRepr) -> Option<Ak> {
        for k in Ak::ALL {
            let views = [k.python_view(), k.numpy_view(), NumRepr::NpAgree(k)];
            if views.contains(&a) && views.contains(&b) {
                return Some(k);
            }
        }
        None
    }
}

/// The scalar numeric representation of an expression.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum NumRepr {
    /// Python `bool` (WASM i32).
    Bool,
    /// Python `int` (WASM i64).
    Int,
    /// Python `float` (WASM f64).
    Float,
    /// Not a scalar number: a string, list, dict, tuple, closure, array, … The BASE
    /// container arms type it.
    NonNum,
    /// Two distinct reprs meet (`a if c else x` with an int and a float arm, `b or a`,
    /// a local assigned an int and a float): no single exact representation. A2 refuses
    /// every `Mixed` binding site from M1; M0 keeps the BASE compute type and records
    /// the site in the census.
    Mixed,
    /// #493b (requirements §2): a NumPy scalar read from `Array[dtype, n]` (or derived from one
    /// by an element cell). Compute type: `Np(bool)` i32, `Np(uint8|int32|int64)` i64 (held at
    /// the dtype width after every op), `Np(float32)` f64 (rounded to f32 per op), `Np(float64)`
    /// f64.
    Np(Dt),
    /// #493b (requirements §2): an agreement value, a Python scalar OR a 64-bit NumPy scalar
    /// depending on the path (`Int ⊔ Np(int64)`, …). Compute type: the kind's.
    NpAgree(Ak),
}

impl NumRepr {
    pub fn is_numeric(self) -> bool {
        matches!(
            self,
            NumRepr::Bool | NumRepr::Int | NumRepr::Float | NumRepr::Np(_) | NumRepr::NpAgree(_)
        )
    }

    /// An element repr (`Np` or `NpAgree`): a value an element cell decides (requirements §3 D6).
    pub fn is_element(self) -> bool {
        matches!(self, NumRepr::Np(_) | NumRepr::NpAgree(_))
    }

    /// The A2 join `⊔`: `r ⊔ r = r`; every join of DISTINCT reprs is `Mixed` (that
    /// includes `Bool ⊔ Int` and `Int ⊔ Float` — bool ⊂ int ⊂ float is CPython's VALUE
    /// promotion, never a representation identity), EXCEPT the #493b agreement joins
    /// (requirements §2 "Joins"): `Int ⊔ Np(int64) = Int ⊔ NpAgree(int64) = Np(int64) ⊔
    /// NpAgree(int64) = NpAgree(int64)`, likewise float64 and bool. A join of two different
    /// points is never a point (XU-4 (f)).
    pub fn join(self, other: NumRepr) -> NumRepr {
        if self == other {
            return self;
        }
        if let Some(k) = Ak::of_views(self, other) {
            return NumRepr::NpAgree(k);
        }
        NumRepr::Mixed
    }

    /// The repr a WASM value type carries (the BASE typers speak `WasmType`).
    pub fn of_wasm_type(t: &WasmType) -> NumRepr {
        match t {
            WasmType::I32 => NumRepr::Bool,
            WasmType::I64 => NumRepr::Int,
            WasmType::F64 => NumRepr::Float,
            _ => NumRepr::NonNum,
        }
    }
}

// Test-only mutant surface (`cfg(test)`, validation V5 N5; review S4): the paired controls
// of the A1/A2 gates, run by `cargo test --workspace` (the release.sh `cargo-test` gate) in
// `numrepr_controls`. Thread-local, so a flipped mutant never leaks into a unit test running in
// parallel. Never compiled into the shipped `pyths`.
//  - `COMPARE_IS_INT` (the agreement control, M1): a comparison typed `Int` — a disagreement
//    with the BASE typer on a cell M1 does NOT change, so the agreement check must record it.
//  - `PRESCAN_BASE_LIVE` (M1): the locals pre-scan answers BASE again (the pre-M1 behaviour),
//    so the pre-scan witnesses' admitted set must change (`prescan_witnesses_admitted_set_is_m1`).
//  - `BIND_LOCAL_CONVERT` (NC1): `bind(Local|AnnLocal, Int, Float) = Convert` — the `x: float = a`
//    widening; W9 through the mutated emitter returns `7.0`.
//  - `BIND_RETURN_TRUTHINESS` (NC2): `bind(HostReturn, Float, Bool) = Truthiness` — the #489
//    lowering; W4 through the mutated emitter returns `true`.
#[cfg(test)]
thread_local! {
    pub(crate) static COMPARE_IS_INT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static PRESCAN_BASE_LIVE: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static BIND_LOCAL_CONVERT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static BIND_RETURN_TRUTHINESS: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

macro_rules! mutant_flag {
    ($fname:ident, $cell:ident) => {
        #[cfg(test)]
        #[inline]
        pub(crate) fn $fname() -> bool {
            $cell.with(|c| c.get())
        }
        #[cfg(not(test))]
        #[inline]
        pub(crate) fn $fname() -> bool {
            false
        }
    };
}
mutant_flag!(mutant_compare_is_int, COMPARE_IS_INT);
mutant_flag!(mutant_prescan_base_live, PRESCAN_BASE_LIVE);
mutant_flag!(mutant_bind_local_convert, BIND_LOCAL_CONVERT);
mutant_flag!(mutant_bind_return_truthiness, BIND_RETURN_TRUTHINESS);

/// V-A2-6c's paired control on the SHIPPED path (the `test-faults` codegen fault `engine_return_coerce`): every
/// scalar numeric HostReturn pair (bool / int / float) answers `MutantConvert`, the deleted `emit_return_coerce`.
#[cfg(all(not(test), feature = "test-faults"))]
#[inline]
fn fault_return_coerce() -> bool {
    crate::test_faults::active().as_deref() == Some("engine_return_coerce")
}
#[cfg(not(all(not(test), feature = "test-faults")))]
#[inline]
fn fault_return_coerce() -> bool {
    false
}

fn is_floor_ceil_alias(canonical: Option<&String>) -> bool {
    matches!(canonical.map(String::as_str), Some("floor" | "ceil"))
}

/// A2: the kinds of binding site (requirements §4B, B.1–B.14). Every binding site of the
/// live emitter asks `bind` with one of these, and nothing else.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum BindSite {
    /// B.4: `x = v` into a local slot.
    Local,
    /// B.4: `x: T = v` (the annotation is not the value's repr; A1).
    AnnLocal,
    /// B.5: `x op= v` (A3 computes the result repr; A2 binds it).
    AugLocal,
    /// B.6: `xs[i] = v` into a list element slot (also the write-back of a list param).
    ListElem,
    /// B.7: an element of a list literal (the slot is the first element's repr).
    ListLit,
    /// B.8: a tuple-unpack target slot.
    TupleElem,
    /// B.1 / D2: `return v` (to the host or to the caller).
    HostReturn,
    /// B.9: a call argument into the callee's annotated parameter slot.
    Arg,
    /// B.2: an `if`-expression arm in value position.
    IfArm,
    /// B.3: an `and` / `or` operand in value position.
    LogicOperand,
    /// B.10: a dict literal / dict store value (refused at admission today).
    DictValue,
    /// B.11: the `reduce` initial value / accumulator (refused at admission today).
    ReduceAcc,
    /// B.12: a lambda body's return (lambdas are refused at admission today).
    LambdaReturn,
    /// B.14: `list.append(v)` (every non-`math` method call is refused at admission today).
    AppendSlot,
}

impl BindSite {
    pub const ALL: [BindSite; 14] = [
        BindSite::Local,
        BindSite::AnnLocal,
        BindSite::AugLocal,
        BindSite::ListElem,
        BindSite::ListLit,
        BindSite::TupleElem,
        BindSite::HostReturn,
        BindSite::Arg,
        BindSite::IfArm,
        BindSite::LogicOperand,
        BindSite::DictValue,
        BindSite::ReduceAcc,
        BindSite::LambdaReturn,
        BindSite::AppendSlot,
    ];

    pub(crate) fn what(self) -> &'static str {
        match self {
            BindSite::Local => "a local variable",
            BindSite::AnnLocal => "an annotated local variable",
            BindSite::AugLocal => "an augmented-assignment target",
            BindSite::ListElem => "a list element slot",
            BindSite::ListLit => "a list-literal element slot",
            BindSite::TupleElem => "a tuple-unpack target",
            BindSite::HostReturn => "the return slot",
            BindSite::Arg => "a call argument slot",
            BindSite::IfArm => "a conditional-expression arm",
            BindSite::LogicOperand => "an `and`/`or` operand",
            BindSite::DictValue => "a dict value slot",
            BindSite::ReduceAcc => "the `reduce` accumulator",
            BindSite::LambdaReturn => "a lambda return",
            BindSite::AppendSlot => "a `list.append` element slot",
        }
    }
}

impl NumRepr {
    /// Every lattice point: the five #493a reprs, the six `Np` points and the three agreement
    /// points (#493b). The bind-table completeness control (`numrepr_bind_table`) ranges over
    /// this list, so every (site, from, slot) triple has a decided answer.
    pub const ALL: [NumRepr; 14] = [
        NumRepr::Bool,
        NumRepr::Int,
        NumRepr::Float,
        NumRepr::NonNum,
        NumRepr::Mixed,
        NumRepr::Np(Dt::U8),
        NumRepr::Np(Dt::I32),
        NumRepr::Np(Dt::I64),
        NumRepr::Np(Dt::F32),
        NumRepr::Np(Dt::F64),
        NumRepr::Np(Dt::Bool),
        NumRepr::NpAgree(Ak::I64),
        NumRepr::NpAgree(Ak::F64),
        NumRepr::NpAgree(Ak::Bool),
    ];
}

/// A2's answer. A binding site has NO Convert outcome (CPython never converts at a binding
/// site); the test-only mutants of NC1/NC2 are the only way to get one.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Bind {
    Identity,
    Refuse(String),
    /// NC1 mutant only (`BIND_LOCAL_CONVERT`): the value is converted into the slot.
    MutantConvert,
    /// NC2 mutant only (`BIND_RETURN_TRUTHINESS`): the value's truth value is returned.
    MutantTruthiness,
}

pub(crate) fn repr_name(r: NumRepr) -> &'static str {
    match r {
        NumRepr::Bool => "bool",
        NumRepr::Int => "int",
        NumRepr::Float => "float",
        NumRepr::NonNum => "non-numeric",
        NumRepr::Mixed => "mixed-type (a join of distinct number types)",
        NumRepr::Np(Dt::U8) => "numpy.uint8",
        NumRepr::Np(Dt::I32) => "numpy.int32",
        NumRepr::Np(Dt::I64) => "numpy.int64",
        NumRepr::Np(Dt::F32) => "numpy.float32",
        NumRepr::Np(Dt::F64) => "numpy.float64",
        NumRepr::Np(Dt::Bool) => "numpy.bool",
        NumRepr::NpAgree(Ak::I64) => "int-or-numpy.int64 (an agreement value)",
        NumRepr::NpAgree(Ak::F64) => "float-or-numpy.float64 (an agreement value)",
        NumRepr::NpAgree(Ak::Bool) => "bool-or-numpy.bool (an agreement value)",
    }
}

/// A2: THE site authority. `bind(site, from, slot)` is `Identity` iff the value's repr IS the
/// slot's repr; everything else is `Refuse` with a message naming the fix. `Mixed` is refused at
/// every binding site (a truth-test position is not a binding site and never asks). Two
/// non-numeric reprs are `Identity` here: the CONTAINER arm (equal pointer types) is checked by
/// the caller against the static container type, as BASE did.
///
/// #493b (requirements §2 "A2 extensions"): the element rows.
///   * `HostReturn`: `Np(uint8|int32|int64)` → `Int`, `Np(float32|float64)` → `Float`,
///     `Np(bool)` → `Bool` and `NpAgree(k)` → `P(k)` are Identity (the OD4(a) boundary: the host
///     decoder makes the Python scalar of the SAME kind); `Np(bool)` → `Int` is Refuse (OS-5);
///     every other `Np`/`NpAgree` → scalar pair is Refuse (D2).
///   * an INTERNAL slot (local, aug, annotated local) holds the pre-scan JOIN: binding a view of
///     `NpAgree(k)` (`P(k)`, `N(k)` or `NpAgree(k)` itself) into an `NpAgree(k)` slot is Identity
///     (the agreement join: `s = 0; s = s + a[i]`); every other element binding into a slot of
///     another repr is Refuse (B.15: the later ops would use one view's cells on the other view).
///   * a call argument (`Arg`), list / tuple / append / dict / reduce / lambda slots: an element
///     value into any other repr is Refuse (fable r3 S1 / r1 F9).
pub fn bind(site: BindSite, from: NumRepr, slot: NumRepr) -> Bind {
    if from == slot && from != NumRepr::Mixed {
        return Bind::Identity;
    }
    if from.is_element() || slot.is_element() {
        return bind_element(site, from, slot);
    }
    if matches!(site, BindSite::Local | BindSite::AnnLocal)
        && from == NumRepr::Int
        && slot == NumRepr::Float
        && mutant_bind_local_convert()
    {
        return Bind::MutantConvert;
    }
    if site == BindSite::HostReturn
        && from == NumRepr::Float
        && slot == NumRepr::Bool
        && mutant_bind_return_truthiness()
    {
        return Bind::MutantTruthiness;
    }
    if site == BindSite::HostReturn
        && [from, slot]
            .iter()
            .all(|r| matches!(r, NumRepr::Bool | NumRepr::Int | NumRepr::Float))
        && fault_return_coerce()
    {
        return Bind::MutantConvert;
    }
    let fix = match site {
        BindSite::HostReturn | BindSite::LambdaReturn => format!(
            "a return never converts, so CPython returns the {} unchanged. Fix: annotate the \
             return as the value's type, or convert explicitly (`{}(v)`)",
            repr_name(from),
            repr_name(slot)
        ),
        BindSite::Arg => "the call passes arguments without conversion. Fix: pass a value of \
                          the parameter's annotated type"
            .to_string(),
        _ => format!(
            "CPython binds the {} unchanged, and the slot holds a {}. Fix: keep one number type \
             per name/slot, or convert explicitly",
            repr_name(from),
            repr_name(slot)
        ),
    };
    Bind::Refuse(format!(
        "[A2 bind:{site:?}] binding a {} value into {} of type {} is not supported on the WASM \
         fast path ({fix}); function stays on the CPython/JS path",
        repr_name(from),
        site.what(),
        repr_name(slot)
    ))
}

/// #493b: the element rows of `bind` (see `bind`'s doc). `from != slot` here.
fn bind_element(site: BindSite, from: NumRepr, slot: NumRepr) -> Bind {
    use NumRepr::*;
    let identity = match site {
        BindSite::HostReturn => match (from, slot) {
            (Np(Dt::U8 | Dt::I32 | Dt::I64), Int) => true,
            (Np(Dt::F32 | Dt::F64), Float) => true,
            (Np(Dt::Bool), Bool) => true,
            (NpAgree(k), s) => k.python_view() == s,
            _ => false,
        },
        // an internal slot holds the pre-scan JOIN: the agreement views bind into it
        BindSite::Local | BindSite::AnnLocal | BindSite::AugLocal => match slot {
            NpAgree(k) => from == k.python_view() || from == k.numpy_view(),
            _ => false,
        },
        _ => false,
    };
    if identity {
        return Bind::Identity;
    }
    let why = match (site, from, slot) {
        (BindSite::HostReturn, Np(Dt::Bool), Int) => "`np.True_.item()` is the Python `bool` \
             `True`, and the WASM boundary never coerces a bool into an int return slot. Fix: annotate the return \
             as `bool`, or convert explicitly (`int(v)`)"
            .to_string(),
        (BindSite::HostReturn | BindSite::LambdaReturn, _, _) => format!(
            "the element value crosses the boundary as the Python scalar of the SAME \
             kind, never converted. Fix: annotate the return as the value's kind ({}), or convert \
             explicitly",
            match from {
                Np(d) if d.is_int() => "`int`",
                Np(d) if d.is_float() => "`float`",
                Np(Dt::Bool) => "`bool`",
                NpAgree(Ak::I64) => "`int`",
                NpAgree(Ak::F64) => "`float`",
                _ => "`bool`",
            }
        ),
        (BindSite::Arg, _, _) => "the callee would apply one view's cells to a \
             value of the other view (CPython still holds the NumPy scalar). Fix: pass a value of the \
             parameter's annotated type (convert explicitly), or annotate the parameter as an array"
            .to_string(),
        _ => format!(
            "CPython keeps the NumPy scalar (and its NEP 50 cells) where the slot holds \
             another kind; a later op would silently switch to Python semantics. Fix: keep one \
             number kind per name/slot, or convert the element explicitly where it is read, e.g. \
             `s = s + {c}(a[i])` for a Python `{c}` accumulator over an array",
            c = match if from.is_element() { from } else { slot } {
                Np(d) if d.is_float() => "float",
                Np(Dt::Bool) => "bool",
                NpAgree(Ak::F64) => "float",
                _ => "int",
            }
        ),
    };
    Bind::Refuse(format!(
        "[A2 bind:{site:?}] binding a {} value into {} of type {} is not supported on the WASM \
         fast path ({why}); function stays on the CPython/JS path",
        repr_name(from),
        site.what(),
        repr_name(slot)
    ))
}

/// The WASM compute type of a numeric repr; `None` for `NonNum` / `Mixed` (the caller
/// falls back to the BASE typer for those, recording `Mixed` in the census). #493b: the element
/// points compute at the dtype's lane (requirements §2 `compute_type`).
pub fn compute_type(r: NumRepr) -> Option<WasmType> {
    match r {
        NumRepr::Bool => Some(WasmType::I32),
        NumRepr::Int => Some(WasmType::I64),
        NumRepr::Float => Some(WasmType::F64),
        NumRepr::NonNum | NumRepr::Mixed => None,
        NumRepr::Np(Dt::Bool) | NumRepr::NpAgree(Ak::Bool) => Some(WasmType::I32),
        NumRepr::Np(Dt::U8 | Dt::I32 | Dt::I64) | NumRepr::NpAgree(Ak::I64) => Some(WasmType::I64),
        NumRepr::Np(Dt::F32 | Dt::F64) | NumRepr::NpAgree(Ak::F64) => Some(WasmType::F64),
    }
}

/// The result repr of an arithmetic cell over two operand reprs (the BASE
/// `arithmetic_op_type` rule): any `Mixed` → `Mixed`; any `NonNum` → `NonNum` (the BASE
/// container arm answers); any `Float` → `Float`; otherwise `Int` (`Bool + Bool` is an
/// int in CPython too).
fn arith(l: NumRepr, r: NumRepr) -> NumRepr {
    if l == NumRepr::Mixed || r == NumRepr::Mixed {
        NumRepr::Mixed
    } else if l == NumRepr::NonNum || r == NumRepr::NonNum {
        NumRepr::NonNum
    } else if l == NumRepr::Float || r == NumRepr::Float {
        NumRepr::Float
    } else {
        NumRepr::Int
    }
}

/// The name environment a typer runs in. The four BASE typers differ ONLY in where a
/// `Name` is looked up and which BASE arm answers a container-shaped expression; the
/// result-repr rules are shared through `repr_of`.
pub trait ReprEnv {
    /// The WASM type bound to `name` in this environment (a capture, a local, a param,
    /// a lambda-scope binding), if any.
    fn name_type(&self, name: &str) -> Option<WasmType>;
    /// #493b: the ELEMENT repr of a local bound to an element value (`x = a[i]`: `Np(d)`; the
    /// accumulator join `NpAgree(k)`), from the pre-scan fixpoint (`FuncContext::np_reprs`).
    /// `None` = the name's repr is its WASM type's (a plain scalar or a container).
    fn name_repr(&self, _name: &str) -> Option<NumRepr> {
        None
    }
    /// The #491 local-shadow half of `user_shadow`: does the CURRENT function bind
    /// `name` locally (a param or local named `abs`/`len`/…)? Only the emit-time
    /// context knows its locals; the pre-scan and lambda typers answer `false`, as
    /// their BASE twins did.
    fn binds_locally(&self, name: &str) -> bool;
    /// The BASE typer of this environment, for the container-shaped arms `repr_of`
    /// keeps (A1.4): a subscript read, an attribute, a tuple/list/dict/closure value.
    fn base_type(&self, em: &WasmEmitter, e: &Expr) -> WasmType;
}

/// The emit-time environment: captures, then the function context's locals/params.
pub struct CtxEnv<'a> {
    pub(super) ctx: &'a FuncContext,
}

impl ReprEnv for CtxEnv<'_> {
    fn name_type(&self, name: &str) -> Option<WasmType> {
        if let Some(cap) = self.ctx.captures.iter().find(|c| c.name == name) {
            return Some(cap.ty.clone());
        }
        self.ctx.get_local(name).map(|(_, wt)| wt)
    }
    fn name_repr(&self, name: &str) -> Option<NumRepr> {
        self.ctx.np_reprs.get(name).copied()
    }
    fn binds_locally(&self, name: &str) -> bool {
        self.ctx.get_local(name).is_some()
    }
    fn base_type(&self, em: &WasmEmitter, e: &Expr) -> WasmType {
        em.expr_type_legacy(e, self.ctx)
    }
}

/// The locals pre-scan environment (`collect_locals`): the partially built locals
/// slice (assignments earlier in source order), then the function's params.
pub struct LocalsEnv<'a> {
    pub locals: &'a [(String, WasmType)],
    pub(super) ctx: &'a FuncContext,
    /// #493b: the element reprs of the locals seen so far (the pre-scan fixpoint's current
    /// iterate); empty outside an array kernel.
    pub(super) np: &'a std::collections::HashMap<String, NumRepr>,
}

impl ReprEnv for LocalsEnv<'_> {
    fn name_type(&self, name: &str) -> Option<WasmType> {
        if let Some((_, ty)) = self.locals.iter().find(|(n, _)| n == name) {
            return Some(ty.clone());
        }
        self.ctx.get_local(name).map(|(_, wt)| wt)
    }
    fn name_repr(&self, name: &str) -> Option<NumRepr> {
        self.np
            .get(name)
            .copied()
            .or_else(|| self.ctx.np_reprs.get(name).copied())
    }
    fn binds_locally(&self, _name: &str) -> bool {
        false
    }
    fn base_type(&self, em: &WasmEmitter, e: &Expr) -> WasmType {
        em.infer_wasm_type_with_locals_legacy(e, self.locals)
    }
}

// A1.5 (deferred at M0): the lambda-scope typers `infer_type_in_scope` /
// `infer_lambda_return_type` keep their BASE bodies — lambdas are refused at admission, so no
// emitted function observes them. Their `ReprEnv` impls land with the lambda admission work.

impl WasmEmitter {
    /// A1: the repr of an expression in an environment. The scalar arms are the ONE
    /// set of result-repr rules; every container-shaped arm is answered by the
    /// environment's BASE typer (A1.4) and mapped back through `NumRepr::of_wasm_type`.
    pub(crate) fn repr_of(&self, e: &Expr, env: &dyn ReprEnv) -> NumRepr {
        use NumRepr::*;
        match &e.kind {
            ExprKind::IntLiteral(_) => Int,
            ExprKind::FloatLiteral(_) => Float,
            ExprKind::BoolLiteral(_) => Bool,
            ExprKind::StringLiteral(_)
            | ExprKind::FString { .. }
            | ExprKind::Tuple(_)
            | ExprKind::List(_)
            | ExprKind::Dict { .. }
            | ExprKind::Lambda { .. }
            | ExprKind::ListComp { .. }
            | ExprKind::DictComp { .. }
            | ExprKind::SetComp { .. } => NonNum,
            // A name: the environment's binding; an unbound name is the BASE default
            // (i64), which admission never lets an emitted body reach. #493b: a local bound
            // to an element value carries its element repr (the pre-scan fixpoint).
            ExprKind::Name(n) => match env.name_repr(n) {
                Some(r) => r,
                None => match env.name_type(n) {
                    Some(t) => NumRepr::of_wasm_type(&t),
                    None => Int,
                },
            },
            // #493b (requirements §2): `repr_of(a[i])` for an array parameter of dtype `d` is
            // `Np(d)` (1-D `a[i]`, 2-D `a[i, j]` / `a[i][j]`).
            ExprKind::Subscript { .. } if self.array_subscript_dtype(e, env).is_some() => {
                NumRepr::Np(Dt::of_array_dtype(
                    self.array_subscript_dtype(e, env).unwrap(),
                ))
            }
            ExprKind::Compare { .. } if mutant_compare_is_int() => Int,
            // #493b (D4 / D6 "Comparison cells"): a comparison with an element operand is a NumPy
            // cell: `Np(bool)`, or `NpAgree(bool)` for an agreement operand against a weak scalar.
            ExprKind::Compare { left, comparisons } => {
                // a chain is the `and` of its links: the join of the link results (a scalar link
                // is a Python `bool`; `Bool ⊔ Np(bool)` is the agreement point)
                let mut prev = self.repr_of(left, env);
                let mut out: Option<NumRepr> = None;
                for (op, rhs) in comparisons {
                    let r = self.repr_of(rhs, env);
                    let link = match super::numrepr_np::np_binop(*op, prev, r) {
                        Some(Ok(t)) => t,
                        Some(Err(_)) => return Mixed,
                        None => Bool,
                    };
                    out = Some(match out {
                        None => link,
                        Some(o) => o.join(link),
                    });
                    prev = r;
                }
                out.unwrap_or(Bool)
            }
            ExprKind::UnaryOp { op, operand } => {
                let r = self.repr_of(operand, env);
                // #493b: an element operand is an element cell (`-u8(5)` → 251, `~np.True_`).
                if let Some(res) = super::numrepr_np::np_unop(*op, r) {
                    return res.unwrap_or(Mixed);
                }
                // A-M3b: a scalar operand's result repr is its A3 table cell's (THE authority).
                if let Some(t) = table_result(crate::numrepr_table::unop_token(*op), &[r]) {
                    return t;
                }
                match op {
                    UnaryOp::Not => Bool,
                    // M1: CPython `-True` / `+True` / `~True` are ints (`-1`, `1`, `-2`); the
                    // BASE typer kept the operand type (W23). The exact lowering is A3's (M3);
                    // until then the typed check refuses the cell (`m1_refused_cell`).
                    UnaryOp::Neg | UnaryOp::Pos | UnaryOp::BitNot if r == Bool => Int,
                    UnaryOp::Neg | UnaryOp::Pos | UnaryOp::BitNot => r,
                }
            }
            ExprKind::BinOp { left, op, right } => {
                let l = self.repr_of(left, env);
                let r = self.repr_of(right, env);
                // #493b (requirements §3 D6): an element operand is an element cell (the NEP 50
                // promotion / product rule); a Refuse cell answers `Mixed` here and is refused by
                // the typed check (`np_cell_refusal`) before any emission.
                if !matches!(op, BinOp::And | BinOp::Or) {
                    if let Some(res) = super::numrepr_np::np_binop(*op, l, r) {
                        return res.unwrap_or(Mixed);
                    }
                }
                // A-M3b: scalar operands answer from their A3 table cell (THE authority); the
                // rules below cover `Mixed` / container operands and the Refuse cells.
                if let Some(t) = crate::numrepr_table::binop_token(*op)
                    .and_then(|tok| table_result(tok, &[l, r]))
                {
                    return t;
                }
                match op {
                    // True division is always a float.
                    BinOp::Div => Float,
                    BinOp::Eq
                    | BinOp::NotEq
                    | BinOp::Lt
                    | BinOp::LtEq
                    | BinOp::Gt
                    | BinOp::GtEq => Bool,
                    // `and` / `or` yield the DECIDING OPERAND: the A2 join of the two
                    // operand reprs. Distinct numeric reprs are `Mixed` (M0: census; the
                    // BASE typer widens them, M1's A2 refuses them in value position).
                    BinOp::And | BinOp::Or => l.join(r),
                    // `**`, `//`, `%`: float if any float operand, else int.
                    BinOp::Pow | BinOp::FloorDiv | BinOp::Mod => arith(l, r),
                    // `+` / `*` also concatenate / repeat containers: a container operand
                    // is the BASE container arm's business.
                    BinOp::Add | BinOp::Mul => arith(l, r),
                    // M1: `Bool & Bool` / `Bool | Bool` / `Bool ^ Bool` are bools in CPython
                    // (W24); the BASE typer said int. The exact lowering is A3's (M3); until
                    // then the typed check refuses the cell. (`&`/`|`/`^`/`<<`/`>>` on a float
                    // raise TypeError: M3.)
                    BinOp::BitAnd | BinOp::BitOr | BinOp::BitXor if l == Bool && r == Bool => Bool,
                    _ => arith(l, r),
                }
            }
            // The conditional expression is the join of its arms (A2): equal reprs keep the
            // repr (M1: `Bool`/`Bool` is `Bool`, with an i32 block in `emit_if_expr`; M0 kept
            // BASE's i64); distinct reprs are `Mixed`.
            ExprKind::IfExpr {
                body, else_body, ..
            } => self.repr_of(body, env).join(self.repr_of(else_body, env)),
            ExprKind::Call { func, args, .. } => self.call_repr(e, func, args, env),
            // Subscript reads, attributes and every other form: the environment's BASE
            // container arm (a `list[int]` element is an int, an `Array[float64]` element
            // a float, a string index a string).
            _ => NumRepr::of_wasm_type(&env.base_type(self, e)),
        }
    }

    /// A1.8: the #491 shadow authority is consulted BEFORE any builtin or math result
    /// rule — a user `def` or a module-level rebinding of the name, or a local binding of
    /// it, means the call is NOT the builtin.
    /// #493b: the dtype of an ARRAY element read `a[i]` / `a[i, j]` / `a[i][j]` (the base, or the
    /// inner base, is a name bound to an `Array[dtype, n]`), else `None`. A bare 2-D row `a[i]`
    /// is refused at admission (G3), so an inner 2-D base here is always the `a[i][j]` form.
    pub(crate) fn array_subscript_dtype(&self, e: &Expr, env: &dyn ReprEnv) -> Option<ArrayDtype> {
        let ExprKind::Subscript { value, index, .. } = &e.kind else {
            return None;
        };
        let (base, nested) = match &value.kind {
            ExprKind::Name(_) => (value.as_ref(), false),
            ExprKind::Subscript { value: inner, .. } => (inner.as_ref(), true),
            _ => return None,
        };
        let ExprKind::Name(n) = &base.kind else {
            return None;
        };
        match env.name_type(n) {
            Some(WasmType::PtrArray { dtype, ndim }) => {
                // The ELEMENT forms only: `a[i]` on 1-D, `a[i, j]` on 2-D, and the OUTER half of
                // `a[i][j]` on 2-D. The INNER `a[i]` of a 2-D access is a row (a buffer pointer in
                // BASE, `PtrArray`), never an element -- answering a dtype there would disagree
                // with BASE at every `img[y][x]` site (the agreement corpus caught it).
                let element = if nested {
                    ndim == 2
                } else {
                    ndim == 1 || matches!(index.kind, ExprKind::Tuple(_))
                };
                element.then_some(dtype)
            }
            _ => None,
        }
    }

    fn call_repr(&self, e: &Expr, func: &Expr, args: &[Expr], env: &dyn ReprEnv) -> NumRepr {
        use NumRepr::*;
        // An engine-only call (`engine_check.rs`): its result repr is CPython's result type.
        if let Some(r) = self.engine_call_repr(func, args, env) {
            return r;
        }
        match &func.kind {
            ExprKind::Name(name) => {
                let user_shadow =
                    self.user_def_names.contains(name.as_str()) || env.binds_locally(name);
                // #493b (D.10 / D.8): `int` / `float` / `abs` of an element operand are element cells.
                if !user_shadow
                    && matches!(name.as_str(), "int" | "float" | "abs")
                    && args.len() == 1
                {
                    let a = self.repr_of(&args[0], env);
                    if let Some(res) = super::numrepr_np::np_builtin1(name, a) {
                        return res.unwrap_or(Mixed);
                    }
                }
                // #493b (D7 / D.10): a bare math alias (`from math import sqrt`) over an element.
                if !user_shadow && !matches!(name.as_str(), "int" | "float" | "abs" | "len" | "pow")
                {
                    if let Some(canonical) = self.math_aliases.get(name) {
                        let reprs: Vec<NumRepr> =
                            args.iter().map(|a| self.repr_of(a, env)).collect();
                        if let Some(res) = super::numrepr_np::np_math(canonical, &reprs) {
                            return res.unwrap_or(Mixed);
                        }
                    }
                }
                // #493b (fable r4 B2): an internal call of an ARRAY KERNEL (a user def, so
                // `user_shadow` holds) carries the callee's BODY return repr (`g(a) + 250` on uint8
                // is `Np(uint8) + Int`), never its annotation (the OD4 conversion is the host
                // decoder's, not `return`'s). A local binding of the name is not that callee.
                if !env.binds_locally(name) {
                    if let Some(r) = self.np_body_reprs.borrow().get(name.as_str()).copied() {
                        return r;
                    }
                    // #493b r2 (codex B3): a kernel the worklist has not decided yet (its ⊥) reads
                    // as its annotation below, and the function being analysed records that its
                    // own answer is not final (`compute_np_body_reprs` keeps it pending).
                    if self.np_body_pending.borrow().contains(name.as_str()) {
                        self.np_saw_pending.set(true);
                    }
                }
                match name.as_str() {
                    "int" if !user_shadow => Int,
                    "float" if !user_shadow => Float,
                    // A-M3b (D10, C.25): the builtin `pow` is the `**` cell (its result repr).
                    "pow"
                        if !user_shadow
                            && !self.math_aliases.contains_key("pow")
                            && args.len() == 2 =>
                    {
                        let (a, b) = (self.repr_of(&args[0], env), self.repr_of(&args[1], env));
                        // #493b (D7 "Forms"): builtin `pow` with an element operand IS the `**` cell
                        if let Some(res) = super::numrepr_np::np_binop(BinOp::Pow, a, b) {
                            return res.unwrap_or(Mixed);
                        }
                        table_result("pow", &[a, b]).unwrap_or_else(|| arith(a, b))
                    }
                    // M1: `abs(True)` is `1` (an int) in CPython (W23); BASE kept the operand.
                    // The typed check refuses the Bool cell until A3's lowering (M3).
                    "abs" if !user_shadow => match args.first().map(|a| self.repr_of(a, env)) {
                        Some(Bool) | None => Int,
                        Some(r) => r,
                    },
                    "len" if !user_shadow => Int,
                    "min" | "max" if !user_shadow => {
                        if args.len() == 2 {
                            arith(self.repr_of(&args[0], env), self.repr_of(&args[1], env))
                        } else {
                            Int
                        }
                    }
                    "map" | "filter" | "sorted" if !user_shadow => NonNum,
                    // A.4 A4-F: the formatting builtins produce a str
                    "str" | "repr" | "format" if !user_shadow => NonNum,
                    "reduce" if !user_shadow => match args.get(2) {
                        Some(init) => self.repr_of(init, env),
                        None => Int,
                    },
                    _ => {
                        // A bare math call (`sqrt(x)` via `from math import`) is a float
                        // unless the name is a user shadow; a user function carries its
                        // annotated return type (D2 makes the body repr equal it).
                        if !user_shadow && self.math_aliases.contains_key(name) {
                            // M1: `floor`/`ceil` return ints in CPython (W22, #516).
                            if is_floor_ceil_alias(self.math_aliases.get(name)) {
                                Int
                            } else {
                                Float
                            }
                        } else if let Some(info) = self.func_info.get(name.as_str()) {
                            NumRepr::of_wasm_type(
                                &to_wasm_type(&info.return_type).unwrap_or(WasmType::I64),
                            )
                        } else {
                            Int
                        }
                    }
                }
            }
            ExprKind::Attribute { value, attr, .. } => {
                // A.4 A4-F: `'template'.format(..)` produces a str
                if attr == "format" && matches!(value.kind, ExprKind::StringLiteral(_)) {
                    return NonNum;
                }
                if let ExprKind::Name(mod_name) = &value.kind {
                    // #493b (D7 / D.10): `math.f(Np(d))` is an element cell (f64 on the widened
                    // value; the transcendentals are refused until #534 C4, `crm-pending`).
                    if mod_name == "math" && math_function_arity(attr.as_str()).is_some() {
                        let reprs: Vec<NumRepr> =
                            args.iter().map(|a| self.repr_of(a, env)).collect();
                        if let Some(res) = super::numrepr_np::np_math(attr.as_str(), &reprs) {
                            return res.unwrap_or(Mixed);
                        }
                    }
                    // M1: `math.floor` / `math.ceil` return ints in CPython (W22, #516); BASE
                    // said f64. The exact lowering (C.9) is A3's (M3); until then the typed
                    // check refuses the cell.
                    if mod_name == "math" && math_function_arity(attr.as_str()).is_some() {
                        return if matches!(attr.as_str(), "floor" | "ceil") {
                            Int
                        } else {
                            Float
                        };
                    }
                }
                NumRepr::of_wasm_type(&env.base_type(self, e))
            }
            _ => Int,
        }
    }
}

/// A1's literal cells: the repr of a scalar literal (the ONE place a literal is typed; A1.4
/// routes the lambda-scope `collect_typed_locals` through it).
pub fn literal_repr(e: &Expr) -> Option<NumRepr> {
    match &e.kind {
        ExprKind::IntLiteral(_) => Some(NumRepr::Int),
        ExprKind::FloatLiteral(_) => Some(NumRepr::Float),
        ExprKind::BoolLiteral(_) => Some(NumRepr::Bool),
        _ => None,
    }
}

impl WasmEmitter {
    /// #493a M1: the A3 cells whose A1 result repr is CPython's from M1 (W22–W24) while their
    /// exact lowering lands with the A3 table at M3: `-`/`+`/`~` of a `bool` (an int),
    /// `abs(bool)` (an int), `bool & | ^ bool` (a bool), and `math.floor` / `math.ceil` (an
    /// int, #516). The BASE lowering produces the OLD type, so until M3 each cell is `Refuse`
    /// (sound by construction; the function runs on the CPython/JS path). The #491 shadow
    /// authority is consulted exactly as in `call_repr`.
    pub(crate) fn m1_refused_cell(&self, e: &Expr, env: &dyn ReprEnv) -> Option<String> {
        let cell = self.a3_delta_cell(e, env)?;
        // #493a M3: every delta cell is LOWERED by A3 (C.9, C.12, C.13) in a non-frozen
        // function, so it is no longer refused (the `M3_CELLS_REFUSED` mutant restores M1).
        m3_cells_refused().then(|| {
            format!(
                "[A3 cell → #493a M3] {cell} is not supported on the WASM fast path until its exact \
                 lowering lands (the v0.2.9 lowering produces the wrong type); function stays on the \
                 CPython/JS path"
            )
        })
    }

    /// The M1 A3 delta cells (A1 answers CPython's repr, BASE did not): the agreement check's
    /// exemption and, at M1, the refusal list.
    pub(crate) fn a3_delta_cell(&self, e: &Expr, env: &dyn ReprEnv) -> Option<&'static str> {
        use NumRepr::*;
        let cell = match &e.kind {
            ExprKind::UnaryOp {
                op: UnaryOp::Neg | UnaryOp::Pos | UnaryOp::BitNot,
                operand,
            } if self.repr_of(operand, env) == Bool => "unary -/+/~ of a bool (CPython: an int)",
            ExprKind::BinOp {
                left,
                op: BinOp::BitAnd | BinOp::BitOr | BinOp::BitXor,
                right,
            } if self.repr_of(left, env) == Bool && self.repr_of(right, env) == Bool => {
                "bool &/|/^ bool (CPython: a bool)"
            }
            ExprKind::Call { func, args, .. } => match &func.kind {
                ExprKind::Name(name) => {
                    let user_shadow =
                        self.user_def_names.contains(name.as_str()) || env.binds_locally(name);
                    if user_shadow {
                        return None;
                    }
                    if name == "abs" && args.first().map(|a| self.repr_of(a, env)) == Some(Bool) {
                        "abs(bool) (CPython: an int)"
                    } else if is_floor_ceil_alias(self.math_aliases.get(name)) {
                        "math.floor/math.ceil (CPython: an int)"
                    } else {
                        return None;
                    }
                }
                ExprKind::Attribute { value, attr, .. }
                    if matches!(&value.kind, ExprKind::Name(m) if m == "math")
                        && matches!(attr.as_str(), "floor" | "ceil") =>
                {
                    "math.floor/math.ceil (CPython: an int)"
                }
                _ => return None,
            },
            _ => return None,
        };
        Some(cell)
    }

    /// The M1 agreement exemption: `expr`'s subtree holds a cell M1 deliberately changes (an
    /// `m1_refused_cell`, or an `if`-expression with two `bool` arms, which M1 lowers to an i32
    /// block). Everywhere else A1 still equals the BASE typer.
    pub(super) fn m1_delta_subtree(&self, expr: &Expr, ctx: &FuncContext) -> bool {
        let env = CtxEnv { ctx };
        let mut hit = false;
        pyths_syntax::walk::walk_expr(expr, &mut |e| {
            if hit {
                return;
            }
            hit = self.a3_delta_cell(e, &env).is_some()
                || self.d10_builtin_pow_delta(e, &env)
                || matches!(&e.kind, ExprKind::IfExpr { body, else_body, .. }
                    if self.repr_of(body, &env) == NumRepr::Bool
                        && self.repr_of(else_body, &env) == NumRepr::Bool);
        });
        hit
    }

    /// #493a A-M3b (D10 / C.25): the agreement exemption of the BUILTIN `pow(a, b)` (a bare `pow`
    /// that no user def, local binding or `from math import` binds). It IS the `**` cell, so A1
    /// answers the table's result repr (`pow(Float, Float)` is a float, as in CPython); the BASE
    /// typer had no `pow` rule and answers the call default. An exemption of the agreement check
    /// only: never a refusal (that is why it is not an `a3_delta_cell`, which the
    /// `M3_CELLS_REFUSED` mutant refuses).
    fn d10_builtin_pow_delta(&self, e: &Expr, env: &dyn ReprEnv) -> bool {
        matches!(&e.kind, ExprKind::Call { func, .. }
            if matches!(&func.kind, ExprKind::Name(n)
                if n == "pow"
                    && !self.user_def_names.contains(n.as_str())
                    && !env.binds_locally(n)
                    && !self.math_aliases.contains_key("pow")))
    }
}

// ============================================================================================
// #493a A3 (M3): the division-family cells (requirements C.4–C.7, D5; issue #519).
// ============================================================================================

/// A division-family cell of a NON-frozen function (a frozen function keeps its v0.2.9 lowering,
/// A5(g)). Every cell raises `ZeroDivisionError` through channel E on a zero divisor (D5,
/// OD2(a)), so each one is a #493-NEW `may_raise` cell (D5c): `is_493_new` is true for all.
/// The integer `//` / `%` cells are NOT here: they stay the exact i64 lowering, whose zero
/// divisor TRAPS (`may_trap`, the restated #496 rule).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum DivCell {
    /// C.4: `Int/Bool / Int/Bool`. Exact (one correctly rounded `f64.div`) when both
    /// `|a|, |b| <= 2^53` (CPython's `long_true_divide` fast path), channel O (`oDiv2p53`)
    /// otherwise; a zero divisor raises (E).
    IntTrueDiv,
    /// C.5: `/` with a `Float` operand; a zero divisor (incl. `-0.0`) raises (E).
    FloatTrueDiv,
    /// C.6: `//` with a `Float` operand: CPython's `float_floor_div` (`_float_div_mod`) over
    /// the in-WASM `fmod`; a zero divisor raises (E).
    FloatFloorDiv,
    /// C.7: `%` with a `Float` operand: CPython's `float_rem` over the in-WASM `fmod`; a zero
    /// divisor raises (E).
    FloatMod,
}

impl DivCell {
    /// The stable cell id (the loud-row / trace key).
    pub fn id(self) -> &'static str {
        match self {
            DivCell::IntTrueDiv => "C.4:int-truediv",
            DivCell::FloatTrueDiv => "C.5:float-truediv",
            DivCell::FloatFloorDiv => "C.6:float-floordiv",
            DivCell::FloatMod => "C.7:float-mod",
        }
    }

    /// Every division-family cell is a channel-E raise site new in #493 (D5c(iii)'s tag).
    pub fn is_493_new(self) -> bool {
        true
    }

    /// The WASM type both operands are converted to before the cell runs.
    pub fn operand_type(self) -> WasmType {
        match self {
            DivCell::IntTrueDiv => WasmType::I64,
            _ => WasmType::F64,
        }
    }
}

/// #493a A-M3b: the A3 table's result repr of `op` over scalar operand reprs (`None` when an
/// operand is not a scalar, or the key is a Refuse entry / outside the table: the caller's
/// container / `Mixed` rules answer then). `repr_of` reads every scalar operator and builtin
/// result repr from here, so A1 and A3 cannot disagree.
pub(crate) fn table_result(op: &str, operands: &[NumRepr]) -> Option<NumRepr> {
    use crate::numrepr_table::{lookup, Res, Sc};
    let sc: Option<Vec<Sc>> = operands
        .iter()
        .map(|r| match r {
            NumRepr::Bool => Some(Sc::Bool),
            NumRepr::Int => Some(Sc::Int),
            NumRepr::Float => Some(Sc::Float),
            NumRepr::NonNum | NumRepr::Mixed | NumRepr::Np(_) | NumRepr::NpAgree(_) => None,
        })
        .collect();
    match lookup(op, &sc?)?.result {
        Res::Sc(Sc::Bool) => Some(NumRepr::Bool),
        Res::Sc(Sc::Int) => Some(NumRepr::Int),
        Res::Sc(Sc::Float) => Some(NumRepr::Float),
        Res::Mixed => Some(NumRepr::Mixed),
        Res::Iter => None,
    }
}

// The M1 behaviour (every A3 delta cell refused) as a `cfg(test)` mutant: the M3 SPOTs of those
// cells go back to refused. Never set outside `numrepr_controls_m3`.
#[cfg(test)]
thread_local! {
    pub(crate) static M3_CELLS_REFUSED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}
#[cfg(test)]
fn m3_cells_refused() -> bool {
    M3_CELLS_REFUSED.with(|c| c.get())
}
#[cfg(not(test))]
#[inline]
fn m3_cells_refused() -> bool {
    false
}
