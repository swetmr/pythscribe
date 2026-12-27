//! #493b Mb1a (requirements §2 "Extensions to #493a's root abstraction", §3 D6 / D7 / D4) — the
//! NumPy ELEMENT cells: the A3 rows whose operands carry an element repr (`Np(d)`, the NumPy
//! scalar read from `Array[d, n]`, or `NpAgree(k)`, the path-dependent agreement value).
//!
//! Two halves:
//!   * the TABLE side (`np_binop`, `np_unop`, `np_builtin1`, `np_math`, `np_store`): pure functions
//!     of the operand reprs that answer the RESULT repr of a cell or its compile-time REFUSAL
//!     (`Refuse`: outside the lattice, outside agreement, op-shaped, CPython TypeError, or
//!     `crm-pending`: a correctly rounded routine of #534 that is not merged). `repr_of` (A1) reads
//!     the result repr from here, the typed check (`np_cell_refusal`) refuses the Refuse rows
//!     BEFORE any emission, and `tests/pythscribe/test_np_cells_authority.py` checks every answer
//!     over the closed alphabet against `verification/np_cells.json` (generated from NumPy 2.5.2
//!     by `tools/np_cells/gen-np-data.py --probe`; the ROOT authority, OB-2).
//!   * the EMIT side (`emit_np_binop`, `emit_np_unaryop`, `emit_np_builtin1`, `emit_np_math_call`,
//!     `emit_np_store`): the lowering of each admitted cell on the dtype's compute lane, with the
//!     guards of requirements §2 "Loud rows (element kinds)":
//!       - the NEP 50 weak-int RANGE CHECK against a sub-64 dtype (`OverflowError`, channel E);
//!       - the per-op WRAP to the dtype width (uint8 / int32) and the per-op f32 rounding (OD3(a));
//!       - OD5(a): int64 overflow / zero division / float64 and float32 zero division REFUSED
//!         through channel R (`np64Wrap`, `npIntZeroDiv`, `npF64ZeroDiv`, `f32ZeroDiv`,
//!         `np64ShiftWrap`, `np64PowOverflow`, `npUnsafeStore`, `agreeRefuse`), never channel O
//!         (the glue would reroute to a non-NumPy twin) and never channel E (a handler would run
//!         where NumPy continues). The ONE exception is not an element loud kind but the D5
//!         `int(float)` cell it reuses: `int(Np(float*))` and `math.floor` / `math.ceil` of a FLOAT
//!         element whose result does not fit an i64 (`int(np.float64(1e20))`) set the channel-O
//!         flag (CPython returns a big int there; an Array kernel never reroutes, so the glue
//!         throws the twinless disposition and pip raises `OverflowError` -- loud, never the
//!         saturated `9223372036854775807` the frozen arm returned). NaN / ±inf there are channel E
//!         (`ValueError` / `OverflowError`), as in CPython;
//!       - the `agreeRefuse` guards on an agreement value (r1 B2 / B3): a comparison whose two
//!         views would convert on different lanes is REFUSED at compile time (`cmp(NpAgree(k),
//!         Np(float32))`), and `math.floor` / `math.ceil` of an `NpAgree(int64)` is the exact
//!         integer under the 2^53 guard (channel R beyond, where the NumPy view rounds);
//!       - the D6 store cells (the S2 raising table for a Python float, the same-kind wrap, the
//!         direct `f32.convert_i64_s` of an int64 element into float32, …).
//!
//! What is REFUSED at compile time in Mb1a (every refusal is CPython-correct by construction: pip
//! runs the exact body, js+wasm the loud NEW-H stub): every transcendental `math.*` on an element
//! and every float-RESULT `**` (`crm-pending`, #534 C4/C5: `plans/PLAN_493_build.md` B-Mb1b),
//! float32 `//` and `%` (the `npy_divmodf` step-rounding sequence, B-Mb1b), the `np.int8` rows of
//! `Np(bool)`, the op-shaped `NpAgree` rows (`**`, `<<`, `>>`), and `NpAgree(bool)` anywhere but
//! a truth test / `not` / a `-> bool` return. Each refusal names its row.
//!
//! This module is a CHILD of `emit` (`#[path]`), so it sees the emitter's private fields.

use pyths_syntax::ast::{Expr, ExprKind};
use pyths_syntax::operators::{BinOp, UnaryOp};
use pyths_syntax::span::Span;
use pyths_types::types::ArrayDtype;
use wasm_encoder::{BlockType, Instruction, MemArg, ValType};

use super::numrepr::{Ak, CtxEnv, Dt, NumRepr};
use super::{FuncContext, Function, WasmEmitter};
use crate::types::WasmType;

// ------------------------------------------------------------------------------------------------
// The refusal ids of the element loud kinds (requirements §2 "Loud rows"), appended to the ONE
// registry `abi::REFUSAL_REASONS` (pinned four ways by NC20). `chanOfLoud k = R` for every one.
// ------------------------------------------------------------------------------------------------
pub const REFUSE_NP_INT_ZERO_DIV: i32 = 7;
pub const REFUSE_NP64_WRAP: i32 = 8;
pub const REFUSE_NP_F64_ZERO_DIV: i32 = 9;
pub const REFUSE_F32_ZERO_DIV: i32 = 10;
pub const REFUSE_NP64_POW_OVERFLOW: i32 = 11;
pub const REFUSE_NP64_SHIFT_WRAP: i32 = 12;
pub const REFUSE_NP_UNSAFE_STORE: i32 = 13;
pub const REFUSE_AGREE: i32 = 14;

/// The cell-id token of a binary operator (`crate::numrepr_table::binop_token` plus the compare
/// tokens it already names).
fn tok(op: BinOp) -> Option<&'static str> {
    crate::numrepr_table::binop_token(op)
}

/// The stable id of an element cell: `np:<op>(<repr>,…)` (the trace key; the authority fixture
/// keys its rows on the same spelling).
pub fn np_cell_id(op: &str, operands: &[NumRepr]) -> String {
    let args: Vec<&str> = operands.iter().map(|r| repr_key(*r)).collect();
    format!("np:{op}({})", args.join(","))
}

/// The fixture spelling of a repr (`verification/np_cells.json` keys).
pub fn repr_key(r: NumRepr) -> &'static str {
    match r {
        NumRepr::Bool => "Bool",
        NumRepr::Int => "Int",
        NumRepr::Float => "Float",
        NumRepr::NonNum => "NonNum",
        NumRepr::Mixed => "Mixed",
        NumRepr::Np(Dt::U8) => "Np(uint8)",
        NumRepr::Np(Dt::I32) => "Np(int32)",
        NumRepr::Np(Dt::I64) => "Np(int64)",
        NumRepr::Np(Dt::F32) => "Np(float32)",
        NumRepr::Np(Dt::F64) => "Np(float64)",
        NumRepr::Np(Dt::Bool) => "Np(bool)",
        NumRepr::NpAgree(Ak::I64) => "NpAgree(int64)",
        NumRepr::NpAgree(Ak::F64) => "NpAgree(float64)",
        NumRepr::NpAgree(Ak::Bool) => "NpAgree(bool)",
    }
}

/// The closed alphabet of `verification/np_cells.json` (requirements §3 D6 "total, explicit,
/// pinned"): the 12 reprs, the 9 element reprs, the binary ops, the unary / builtin ops and the
/// store destinations. The in-crate totality control (`numrepr_np_controls`) walks EXACTLY these
/// lists against the authority file and the generator hard-codes the same lists; a CLI printer of
/// the alphabet is a backlog item (B-Mb1a), so outside `cfg(test)` the lists are reference data.
#[cfg_attr(not(test), allow(dead_code))]
pub const NP_REPRS: [NumRepr; 12] = [
    NumRepr::Np(Dt::U8),
    NumRepr::Np(Dt::I32),
    NumRepr::Np(Dt::I64),
    NumRepr::Np(Dt::F32),
    NumRepr::Np(Dt::F64),
    NumRepr::Np(Dt::Bool),
    NumRepr::NpAgree(Ak::I64),
    NumRepr::NpAgree(Ak::F64),
    NumRepr::NpAgree(Ak::Bool),
    NumRepr::Int,
    NumRepr::Float,
    NumRepr::Bool,
];
#[cfg_attr(not(test), allow(dead_code))]
pub const NP_BINARY_OPS: [BinOp; 18] = [
    BinOp::Add,
    BinOp::Sub,
    BinOp::Mul,
    BinOp::Div,
    BinOp::FloorDiv,
    BinOp::Mod,
    BinOp::Pow,
    BinOp::BitAnd,
    BinOp::BitOr,
    BinOp::BitXor,
    BinOp::ShiftLeft,
    BinOp::ShiftRight,
    BinOp::Eq,
    BinOp::NotEq,
    BinOp::Lt,
    BinOp::LtEq,
    BinOp::Gt,
    BinOp::GtEq,
];
#[cfg_attr(not(test), allow(dead_code))]
pub const NP_UNARY_OPS: [&str; 9] = [
    "neg", "pos", "invert", "not", "abs", "int", "float", "truth", "index",
];
/// The `math.*` names the element table answers (every `MATH_FUNCTIONS` entry of A3).
#[cfg_attr(not(test), allow(dead_code))]
pub const NP_MATH_OPS: [&str; 17] = [
    "sqrt", "fabs", "floor", "ceil", "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin",
    "acos", "atan", "atan2", "pow", "hypot",
];
#[cfg_attr(not(test), allow(dead_code))]
pub const NP_STORE_DTYPES: [Dt; 5] = [Dt::U8, Dt::I32, Dt::I64, Dt::F32, Dt::F64];

type NpRes = Result<NumRepr, String>;

fn refuse(cell: &str, why: &str) -> NpRes {
    Err(format!(
        "[#493b element cell {cell}] {why}; function stays on the CPython/JS path"
    ))
}

/// NEP 50 strong–strong promotion of two element dtypes (NumPy 2.5.2 `np.result_type`).
fn promote(a: Dt, b: Dt) -> Dt {
    use Dt::*;
    match (a, b) {
        (x, y) if x == y => x,
        (Bool, d) | (d, Bool) => d,
        (F64, _) | (_, F64) => F64,
        (F32, I64) | (I64, F32) | (F32, I32) | (I32, F32) => F64,
        (F32, U8) | (U8, F32) => F32,
        (I64, _) | (_, I64) => I64,
        (I32, U8) | (U8, I32) => I32,
        _ => unreachable!("promote({a:?}, {b:?})"),
    }
}

/// The element dtype a WEAK Python scalar takes against an element dtype `d` (NEP 50: the weak
/// scalar keeps the partner's dtype; a Python float against an int dtype gives float64; a Python
/// int / bool against `np.bool` gives int64).
fn weak_against(weak: NumRepr, d: Dt) -> Dt {
    match (weak, d) {
        (NumRepr::Float, Dt::F32) => Dt::F32,
        (NumRepr::Float, _) => Dt::F64,
        // a weak Python bool against `np.bool` stays a bool (`np.True_ + True` is `np.True_`); a weak
        // Python int against `np.bool` is int64 (`np.True_ + 1` is `np.int64(2)`)
        (NumRepr::Int, Dt::Bool) => Dt::I64,
        (_, d) => d,
    }
}

fn is_cmp(op: BinOp) -> bool {
    matches!(
        op,
        BinOp::Eq | BinOp::NotEq | BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq
    )
}

// ------------------------------------------------------------------------------------------------
// Test-only mutant surface (`cfg(test)`; validation d′), flipped in `numrepr_np_controls`: each
// restores ONE pre-r1 defect of the Mb1a review (2026-10-30, opus r1), so its paired control is a
// RED-proof. Thread-local, never compiled into the shipped `pyths`.
//  - `CMP_LANE_HAS_F32` (r1 B1): the comparison lane chosen by an ad-hoc "an f32 side is present"
//    predicate instead of `promote` (`f32 == int32` ran on the f32 lane: 16777216.0 == 16777217).
//  - `AGREE_CMP_RESULT_ONLY` (r1 B2): the agreement product rule checks only the result repr of a
//    comparison, not the views' conversion lanes (`cmp(NpAgree(k), Np(float32))` admitted).
//  - `FLOOR_AGREE_F64_ROUTE` (r1 B3): `math.floor` / `math.ceil` of an `NpAgree(int64)` widened to
//    f64 without the 2^53 guard (the Python view floors `2**53 + 1` exactly; the lowering rounded).
//  - `INDEX_BOOL_ADMITTED` (r1 S1): a Python `bool` index on an Array lowered as the element 1.
//  - `XFER_ANY_ARRAY` (NC-B54, TO-B2): the A2 Arg bind accepts any `Array` argument at any `Array`
//    callee param (a 2-D caller reaches a 1-D callee, which reads the buffer with the wrong shape).
//  - `ELEMENT_MATH_HOST_IMPORT` (NC-B58, TO-B9): an element transcendental lowered through a host
//    `math` import (the deleted frozen lowering) instead of the `crm-pending` refusal.
//  - `HEAP_NO_CRM_REGION` (NC-B43 (b)): the pool and the heap placed without the spliced region, so
//    the first array allocation lands on the CRM tables.
// The codex r2 review (2026-10-30; B1, B2, B3, S1 and the siblings of the same class, "a value
// carried past the representation decision"):
//  - `JOIN_OMITS_ENTRY_AND_LOOP` (r2 B1): the binding authority skips the parameter's entry value
//    and the `for` target, so `n = a[0]` under a false `if` still tags the Python-int `n` as uint8.
//  - `CHAIN_SLOT_UNTAGGED` (r2 B2): a chain capture slot re-tagged with its type only (the repr
//    dropped), so the next link compares the captured float32 as a Python float.
//  - `RETURN_TAGS_SIX_SWEEPS` (r2 B3): the return-repr analysis as six ascending-name sweeps with no
//    ⊥ (the pre-r2 form): an 8-deep helper chain and every recursion read the annotation.
//  - `INDEX_FLOAT_ADMITTED` (r2 S1): a Python `float` axis of a 2-D tuple index truncated.
//  - `LIST_LIT_FIRST_UNBOUND` (r2 B1 sibling): the first element of a list literal not bound into
//    the literal's slot, so `[a[0]]` holds a uint8 that reads back as a Python int.
// The codex r3 review (2026-10-30; B1, S2, S3, S4):
//  - `LEFT_CHECK_BEFORE_RIGHT` (r3 B1): the LEFT operand's conversion check (the NEP 50 weak-int range
//    check, the `agreeRefuse` 2^53 guard) emitted before the RIGHT operand is evaluated, so a mutating
//    helper on the right never runs when the left raises (`n + bump(a, out)`: CPython raises WITH
//    `out = [7]`; the mutant raises with `out = [0]`), and a right operand that raises itself
//    (`n + a[5]`) is pre-empted by the left's OverflowError (CPython: IndexError).
//  - `EMPTY_JOIN_RESOLVES` (r3 S2): a kernel whose every `return` is a call of a still-pending kernel
//    (an EMPTY join, ⊥) resolves to "no element repr" instead of staying pending, so its callers
//    read its annotation (a fictitious Python-int path) and the answer depends on definition order.
//  - `MOD_INHERITS_MIN_GUARD` (r3 S3): `%` keeps `//`'s `i64Min // -1` refusal; `i64Min % -1` is 0
//    exactly (CPython and NumPy), a value row.
//  - `SHIFT_ZERO_BASE_REFUSED` (r3 S4): an int64 `<<` by a count >= 64 refused unconditionally; with a
//    zero left operand NumPy's 0 IS the exact `0 * 2^b`, a value row (`np64ShiftWrap` holds only when
//    the count is negative or NumPy's result differs from the exact shift).
#[cfg(test)]
thread_local! {
    pub(crate) static CMP_LANE_HAS_F32: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static AGREE_CMP_RESULT_ONLY: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static FLOOR_AGREE_F64_ROUTE: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static INDEX_BOOL_ADMITTED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static XFER_ANY_ARRAY: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static ELEMENT_MATH_HOST_IMPORT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static HEAP_NO_CRM_REGION: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static JOIN_OMITS_ENTRY_AND_LOOP: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static CHAIN_SLOT_UNTAGGED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static RETURN_TAGS_SIX_SWEEPS: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static INDEX_FLOAT_ADMITTED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static LIST_LIT_FIRST_UNBOUND: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static LEFT_CHECK_BEFORE_RIGHT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static EMPTY_JOIN_RESOLVES: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static MOD_INHERITS_MIN_GUARD: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    pub(crate) static SHIFT_ZERO_BASE_REFUSED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

macro_rules! np_mutant_flag {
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
np_mutant_flag!(mutant_cmp_lane_has_f32, CMP_LANE_HAS_F32);
np_mutant_flag!(mutant_agree_cmp_result_only, AGREE_CMP_RESULT_ONLY);
np_mutant_flag!(mutant_floor_agree_f64_route, FLOOR_AGREE_F64_ROUTE);
np_mutant_flag!(mutant_index_bool_admitted, INDEX_BOOL_ADMITTED);
np_mutant_flag!(mutant_xfer_any_array, XFER_ANY_ARRAY);
np_mutant_flag!(mutant_element_math_host_import, ELEMENT_MATH_HOST_IMPORT);
np_mutant_flag!(mutant_heap_no_crm_region, HEAP_NO_CRM_REGION);
np_mutant_flag!(mutant_join_omits_entry_and_loop, JOIN_OMITS_ENTRY_AND_LOOP);
np_mutant_flag!(mutant_chain_slot_untagged, CHAIN_SLOT_UNTAGGED);
// read only under `cfg(test)` (the pre-r2 analysis it restores exists only there)
#[cfg(test)]
#[inline]
pub(crate) fn mutant_return_tags_six_sweeps() -> bool {
    RETURN_TAGS_SIX_SWEEPS.with(|c| c.get())
}
np_mutant_flag!(mutant_index_float_admitted, INDEX_FLOAT_ADMITTED);
np_mutant_flag!(mutant_list_lit_first_unbound, LIST_LIT_FIRST_UNBOUND);
np_mutant_flag!(mutant_left_check_before_right, LEFT_CHECK_BEFORE_RIGHT);
np_mutant_flag!(mutant_empty_join_resolves, EMPTY_JOIN_RESOLVES);
np_mutant_flag!(mutant_mod_inherits_min_guard, MOD_INHERITS_MIN_GUARD);
np_mutant_flag!(mutant_shift_zero_base_refused, SHIFT_ZERO_BASE_REFUSED);

/// The view an element repr COMPUTES as: an agreement value's NumPy view (`np.int64` /
/// `np.float64` / `np.bool`); every other repr itself. Used only where the two views are already
/// known to agree (an admitted agreement cell).
fn compute_view(r: NumRepr) -> NumRepr {
    match r {
        NumRepr::NpAgree(k) => k.numpy_view(),
        other => other,
    }
}

/// The dtype NumPy COMPARES two operands in: the ONE promotion authority (`promote` for two
/// elements, `weak_against` for a weak Python scalar against an element) applied to a comparison
/// link (r1 B1; requirements §3 D4 / D6 "Comparison cells"). Never a second, ad-hoc predicate:
/// `Np(float32)` against `Np(int32|int64)` compares in float64 (`promote`), against `Np(uint8)` in
/// float32, against a weak Python int / float in float32 (`weak_against`). Two weak Python scalars
/// compare as CPython does: int-like exactly (i64), with a float on f64 (the `agreeRefuse` (d)
/// guard owns `|i| > 2^53` against an agreement side). An agreement operand compares as its
/// compute view (its views agree on the lane by admission, `agree_binop`).
pub fn cmp_dtype(a: NumRepr, b: NumRepr) -> Dt {
    use NumRepr::*;
    match (compute_view(a), compute_view(b)) {
        (Np(x), Np(y)) => promote(x, y),
        (Np(x), w) | (w, Np(x)) => weak_against(w, x),
        (Float, _) | (_, Float) => Dt::F64,
        _ => Dt::I64,
    }
}

/// The result dtype of an ARITHMETIC element cell (no `NpAgree` operand, at least one `Np`), or
/// the reason it is refused. `None` for a comparison (handled by the caller).
fn arith_dtype(op: BinOp, l: NumRepr, r: NumRepr, cell: &str) -> Result<Dt, String> {
    use NumRepr::*;
    let d = match (l, r) {
        (Np(a), Np(b)) => promote(a, b),
        (Np(a), w) | (w, Np(a)) => weak_against(w, a),
        _ => unreachable!(),
    };
    // `Np(bool)` rows (requirements §3 D6 "Np(bool) cells")
    if d == Dt::Bool {
        return match op {
            BinOp::Add | BinOp::BitOr | BinOp::Mul | BinOp::BitAnd | BinOp::BitXor => Ok(Dt::Bool),
            BinOp::Div => Ok(Dt::F64),
            BinOp::Sub => refuse(
                cell,
                "`np.bool - np.bool` raises TypeError in NumPy (cpython-typeerror)",
            )
            .map(|_| Dt::Bool),
            _ => refuse(
                cell,
                "the NumPy result dtype is `int8`, outside the lattice (outside-lattice)",
            )
            .map(|_| Dt::Bool),
        };
    }
    match op {
        BinOp::Div => Ok(if d == Dt::F32 {
            Dt::F32
        } else if d.is_float() {
            d
        } else {
            Dt::F64
        }),
        BinOp::BitAnd | BinOp::BitOr | BinOp::BitXor | BinOp::ShiftLeft | BinOp::ShiftRight
            if d.is_float() =>
        {
            refuse(
                cell,
                "a bitwise / shift operator on a NumPy float raises TypeError (cpython-typeerror)",
            )
            .map(|_| d)
        }
        BinOp::Pow if d.is_float() => refuse(
            cell,
            "a float-result element `**` is the correctly rounded `cr_powf` / `crm_pow` routine, \
             which is not available for an element value yet (crm-pending)",
        )
        .map(|_| d),
        BinOp::FloorDiv | BinOp::Mod if d == Dt::F32 => refuse(
            cell,
            "float32 `//` / `%` is NumPy's `npy_divmodf` step-rounding sequence, which a compiled \
             kernel does not support yet (crm-pending)",
        )
        .map(|_| d),
        BinOp::MatMul => refuse(
            cell,
            "`@` on a NumPy scalar raises TypeError (cpython-typeerror)",
        )
        .map(|_| d),
        _ => Ok(d),
    }
}

/// THE element table, binary half: `None` when neither operand is an element repr (the scalar A3
/// table answers), else the result repr or the refusal (requirements §2 "A3 results: the product
/// rule", §3 D6).
pub fn np_binop(op: BinOp, l: NumRepr, r: NumRepr) -> Option<NpRes> {
    use NumRepr::*;
    if !(l.is_element() || r.is_element()) {
        return None;
    }
    let t = tok(op).unwrap_or("matmul");
    let cell = np_cell_id(t, &[l, r]);
    if matches!(l, NonNum | Mixed) || matches!(r, NonNum | Mixed) {
        return Some(refuse(&cell, "a non-numeric or mixed-type operand"));
    }
    // the agreement product rule (requirements §2)
    if matches!(l, NpAgree(_)) || matches!(r, NpAgree(_)) {
        return Some(agree_binop(op, l, r, &cell));
    }
    if is_cmp(op) {
        return Some(Ok(Np(Dt::Bool)));
    }
    Some(arith_dtype(op, l, r, &cell).map(Np))
}

/// The product rule: substitute each `NpAgree(k)` operand by its two views; any Refuse → Refuse;
/// equal results → that repr; a pair of views of one kind → `NpAgree(k')`; else Refuse
/// (`outside-agreement`). The op-shaped rows (`**`, `<<`, `>>`) and every `NpAgree(bool)` cell are
/// Refuse (requirements §2 "The agreement points").
fn agree_binop(op: BinOp, l: NumRepr, r: NumRepr, cell: &str) -> NpRes {
    use NumRepr::*;
    if matches!(l, NpAgree(Ak::Bool)) || matches!(r, NpAgree(Ak::Bool)) {
        return refuse(
            cell,
            "an agreement bool (`True + True` is 2 where `np.True_ + np.True_` is `np.True_`) is \
             admitted only in a truth test, `not` and a `-> bool` return (outside-agreement)",
        );
    }
    if matches!(op, BinOp::Pow | BinOp::ShiftLeft | BinOp::ShiftRight) {
        return refuse(
            cell,
            "`**` / `<<` / `>>` of an agreement value diverge between the Python view (exact) and \
             the NumPy view (64-bit): op-shaped, compile-time Refuse (`s ** 2` at `s = 2**53+1`)",
        );
    }
    let views = |x: NumRepr| -> Vec<NumRepr> {
        match x {
            NpAgree(k) => vec![k.python_view(), k.numpy_view()],
            other => vec![other],
        }
    };
    // r1 B2 (user decision 2026-10-30, plan §9): a COMPARISON of an agreement value is a value cell
    // only when its two views CONVERT the same way, not only when both give `Np(bool)`. Against an
    // `Np(float32)` element they do not: the Python view (a weak `int` / `float`) is cast to float32
    // (NEP 50), the NumPy view (`np.int64` / `np.float64`) promotes to float64 -- so `s == f[0]`
    // differs between the paths for |s| > 2^24 (far below the (d) guard). Refused, naming the fix.
    // The float64 partner keeps NC-B50 (both views convert through float64; the (d) guard at 2^53).
    if is_cmp(op) && !mutant_agree_cmp_result_only() {
        let mut lanes: Vec<Lane> = Vec::new();
        for a in views(l) {
            for b in views(r) {
                let lane = lane_of(cmp_dtype(a, b));
                if !lanes.contains(&lane) {
                    lanes.push(lane);
                }
            }
        }
        if lanes.len() > 1 {
            return refuse(
                cell,
                "the Python view and the NumPy view of the agreement value compare on different lanes \
                 against a float32 element (a weak Python scalar is cast to float32, `np.int64` / \
                 `np.float64` promote to float64), so the two paths can disagree: outside-agreement. \
                 Make the lane explicit: `float(s)` on the accumulator (both views a Python float), or \
                 `np.float32(...)` / `float(x)` on the element side",
            );
        }
    }
    let mut results: Vec<NumRepr> = Vec::new();
    for a in views(l) {
        for b in views(r) {
            let res =
                if a.is_element() || b.is_element() {
                    match np_binop(op, a, b) {
                        Some(Ok(t)) => t,
                        Some(Err(e)) => return Err(e),
                        None => unreachable!(),
                    }
                } else {
                    // both views Python scalars: the scalar A3 table's result repr
                    match crate::numrepr_table::binop_token(op)
                        .and_then(|tk| super::numrepr::table_result(tk, &[a, b]))
                    {
                        Some(t) if t != Mixed => t,
                        _ => return refuse(
                            cell,
                            "the Python-view cell of the agreement value is itself Refuse / Mixed \
                             (outside-agreement)",
                        ),
                    }
                };
            if !results.contains(&res) {
                results.push(res);
            }
        }
    }
    match results.as_slice() {
        [one] => Ok(*one),
        [a, b] => match Ak::of_views(*a, *b) {
            Some(k) => Ok(NpAgree(k)),
            None => refuse(
                cell,
                "the Python view and the NumPy view give different kinds (the weak Python int keeps \
                 the partner dtype where `np.int64` promotes it): outside-agreement",
            ),
        },
        _ => refuse(cell, "the views give more than two result kinds (outside-agreement)"),
    }
}

/// THE element table, unary half (`-`, `+`, `~`, `not`).
pub fn np_unop(op: UnaryOp, x: NumRepr) -> Option<NpRes> {
    use NumRepr::*;
    if !x.is_element() {
        return None;
    }
    let t = crate::numrepr_table::unop_token(op);
    let cell = np_cell_id(t, &[x]);
    Some(match (op, x) {
        (UnaryOp::Not, _) => Ok(Bool),
        (_, NpAgree(Ak::Bool)) => refuse(
            &cell,
            "an agreement bool admits only a truth test / `not` (outside-agreement)",
        ),
        (UnaryOp::Neg | UnaryOp::Pos, Np(Dt::Bool)) => refuse(
            &cell,
            "unary `-` / `+` of `np.bool` raises TypeError (cpython-typeerror)",
        ),
        (UnaryOp::BitNot, Np(Dt::Bool)) => Ok(Np(Dt::Bool)),
        (UnaryOp::BitNot, Np(d)) if d.is_float() => refuse(
            &cell,
            "`~` of a NumPy float raises TypeError (cpython-typeerror)",
        ),
        (UnaryOp::BitNot, NpAgree(Ak::F64)) => {
            refuse(&cell, "`~` of a float raises TypeError (cpython-typeerror)")
        }
        (_, r) => Ok(r),
    })
}

/// THE element table, builtin half: `int(x)`, `float(x)`, `abs(x)` of an element.
pub fn np_builtin1(name: &str, x: NumRepr) -> Option<NpRes> {
    use NumRepr::*;
    if !x.is_element() {
        return None;
    }
    let cell = np_cell_id(name, &[x]);
    Some(match (name, x) {
        (_, NpAgree(Ak::Bool)) => refuse(
            &cell,
            "an agreement bool admits only a truth test / `not` (outside-agreement)",
        ),
        ("int", Np(d)) if d.is_int() || d == Dt::Bool => Ok(Int),
        ("int", Np(_)) => Ok(Int),
        ("int", NpAgree(_)) => Ok(Int),
        ("float", _) => Ok(Float),
        ("abs", r) => Ok(r),
        _ => refuse(&cell, "no element cell for this builtin"),
    })
}

/// THE element table, `math.*` half (D7 / D.10): `sqrt`, `fabs`, `floor`, `ceil` are native on the
/// widened value; every transcendental (and `math.pow`) is `crm-pending` until #534 C4 (B-Mb1b).
pub fn np_math(canonical: &str, args: &[NumRepr]) -> Option<NpRes> {
    use NumRepr::*;
    if !args.iter().any(|a| a.is_element()) {
        return None;
    }
    let cell = np_cell_id(&format!("math.{canonical}"), args);
    if args
        .iter()
        .any(|a| matches!(a, NonNum | Mixed | NpAgree(Ak::Bool)))
    {
        return Some(refuse(
            &cell,
            "a non-numeric, mixed-type or agreement-bool argument",
        ));
    }
    Some(match canonical {
        "sqrt" | "fabs" if args.len() == 1 => Ok(Float),
        "floor" | "ceil" if args.len() == 1 => Ok(Int),
        _ if mutant_element_math_host_import() => Ok(Float),
        _ => refuse(
            &cell,
            "`math.*` on an element value is the binary64 correctly rounded routine, not \
             available for an element value yet (crm-pending)",
        ),
    })
}

/// r1 B3: the `math.*` cells whose VALUE is admitted only under the `agreeRefuse` 2^53 guard. The two
/// views of `math.floor(s)` / `math.ceil(s)` at `s: NpAgree(int64)` differ past 2^53: CPython floors a
/// Python `int` exactly (`int.__floor__`), while `np.int64` has no `__floor__` and goes through
/// `float` (`math.floor(np.int64(2**53 + 1))` is `9007199254740992`). Within ±2^53 both views are the
/// exact integer, so the cell is the identity on the guarded i64. The authority fixture records the
/// same rows with `"guard": "agreeRefuse-2p53"` (derived from the views' VALUES by the generator),
/// and the two-sided differential checks this predicate against that column.
pub fn np_math_agree_guard(canonical: &str, args: &[NumRepr]) -> bool {
    matches!(canonical, "floor" | "ceil") && args.len() == 1 && args[0] == NumRepr::NpAgree(Ak::I64)
}

/// The compile-time admissibility of an element STORE `a[i] = v` into dtype `dest` from a value of
/// repr `from` (requirements §2 "Agreement stores", §3 D6 "Stores into an int element"). The
/// value-dependent guards are the emitter's (`emit_np_store`).
pub fn np_store(dest: Dt, from: NumRepr) -> Result<(), String> {
    use NumRepr::*;
    let cell = np_cell_id(&format!("store[{}]", dest.numpy_name()), &[from]);
    match from {
        Int | Float | Bool | Np(_) => Ok(()),
        NpAgree(Ak::I64) if matches!(dest, Dt::I64 | Dt::F64) => Ok(()),
        NpAgree(Ak::F64) if dest == Dt::F64 => Ok(()),
        NpAgree(_) => refuse(
            &cell,
            "the Python view and the NumPy view of an agreement value store different bits into this \
             element dtype (a uint8/int32 store raises vs wraps; a float32 store rounds via f64 vs \
             directly; a bool stores 0/1 vs the logical value): outside-agreement",
        )
        .map(|_| ()),
        NonNum | Mixed => refuse(&cell, "a non-numeric or mixed-type value").map(|_| ()),
    }
}

/// The index lane (requirements §3 D6, XU-4 (e)): `{Int, Bool, Np(int*), NpAgree(int64)}` index a
/// container; an `Np(bool)` / `NpAgree(bool)` index is a MASK in NumPy and an `Np(float*)` /
/// `NpAgree(float64)` / Python `Float` index raises (TypeError on a list, IndexError on an array).
/// r2 S1: the Python `Float` row is HERE, the one check every axis of every index form passes
/// through (`np_cell_refusal`'s Subscript arm), so `a[0.5, 0]` and `a[0.5, 0] = 99` are refused
/// like the 1-D `a[0.5]` (A3 C.14 checks only the outer index expression, which is a tuple there).
pub fn np_index_ok(r: NumRepr) -> Result<(), String> {
    use NumRepr::*;
    match r {
        Float if !mutant_index_float_admitted() => Err(
            "[#493b index lane] a Python float as an index raises in CPython (TypeError on a list, \
             IndexError on an array), never a truncated axis; function stays on the CPython/JS path"
                .into(),
        ),
        Np(Dt::Bool) | NpAgree(Ak::Bool) => Err(
            "[#493b index lane] a NumPy bool as an index selects a MASK (`x[np.True_]` is a view of \
             every row), never the element 1; function stays on the CPython/JS path"
                .into(),
        ),
        Np(d) if d.is_float() => Err(
            "[#493b index lane] a NumPy float as an index raises TypeError in CPython; function \
             stays on the CPython/JS path"
                .into(),
        ),
        NpAgree(Ak::F64) => Err(
            "[#493b index lane] a float as an index raises TypeError in CPython; function stays on \
             the CPython/JS path"
                .into(),
        ),
        _ => Ok(()),
    }
}

/// The index lane of an ARRAY subscript `a[i]` / `a[i, j]` / `a[i][j]` (requirements §3 D6, r10 XU-4
/// (e): EXACTLY `{Int, Np(uint8|int32|int64), NpAgree(int64)}`): `np_index_ok` plus the Python `bool`
/// refusal (r1 S1). NumPy reads a Python `bool` index as a MASK, never as the element 0 / 1:
/// `x[True]` is the `(1, n)` view of every row and `x[n > 0] = 7` writes EVERY element (a silent
/// wrong write-back if lowered as index 1). A list / tuple subscript keeps CPython's `lst[True]`
/// (= `lst[1]`), so this lane is consulted only when the subscript base is an Array.
pub fn np_array_index_ok(r: NumRepr) -> Result<(), String> {
    if r == NumRepr::Bool && !mutant_index_bool_admitted() {
        return Err(
            "[#493b index lane] a Python bool as an Array index selects a MASK in NumPy (`x[True]` is \
             a (1, n) view, `x[flag] = v` writes every element), never the element 0 / 1; the admitted \
             index lane is exactly {int, np.uint8, np.int32, np.int64}: write `int(flag)` for the \
             element; function stays on the CPython/JS path"
                .into(),
        );
    }
    np_index_ok(r)
}

// ================================================================================================
// The EMIT side.
// ================================================================================================

/// The compute lane an element cell runs on.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Lane {
    I64,
    F64,
    /// f64 values that are exactly f32 (rounded after every op).
    F32,
}

fn lane_of(d: Dt) -> Lane {
    match d {
        Dt::U8 | Dt::I32 | Dt::I64 | Dt::Bool => Lane::I64,
        Dt::F32 => Lane::F32,
        Dt::F64 => Lane::F64,
    }
}

/// What ONE operand of an element cell needs after its evaluation and before it lies on the cell's
/// lane: its repr `r` and compute type `ct`, the `lane` and result dtype `res` it converts for, and
/// its two possible check sites -- the NEP 50 weak-int range check (`range_check`, channel E, only a
/// weak `Int` meeting a sub-64 int dtype on the i64 lane) and the `agreeRefuse` 2^53 guard
/// (`guard_2p53`, channel R, an i64 meeting the f64 lane). `emit_np_operand_pair` orders the two
/// operands' evaluations and checks from these plans (r3 codex B1).
#[derive(Clone, Debug)]
struct OperandPlan {
    r: NumRepr,
    ct: WasmType,
    lane: Lane,
    res: Dt,
    range_check_requested: bool,
    guard_2p53: bool,
}

impl OperandPlan {
    fn new(r: NumRepr, lane: Lane, res: Dt, range_check: bool, guard_2p53: bool) -> Self {
        OperandPlan {
            r,
            ct: super::numrepr::compute_type(r).unwrap_or(WasmType::I64),
            lane,
            res,
            range_check_requested: range_check,
            guard_2p53,
        }
    }

    /// The weak-int range check applies: a weak `Int` on the i64 lane of a sub-64 int result dtype
    /// (`emit_weak_int_range_check` is a no-op for int64 / float dtypes).
    fn range_check(&self) -> bool {
        self.range_check_requested
            && self.r == NumRepr::Int
            && self.ct == WasmType::I64
            && self.lane == Lane::I64
            && matches!(self.res, Dt::U8 | Dt::I32)
    }

    /// This operand emits a raise / refuse site (so the other operand must be evaluated first).
    fn has_check(&self) -> bool {
        self.range_check()
            || (self.guard_2p53 && self.ct == WasmType::I64 && self.lane == Lane::F64)
    }
}

/// The dtype an element repr computes at (an agreement value: its NumPy view's).
fn dtype_of(r: NumRepr) -> Option<Dt> {
    match r {
        NumRepr::Np(d) => Some(d),
        NumRepr::NpAgree(Ak::I64) => Some(Dt::I64),
        NumRepr::NpAgree(Ak::F64) => Some(Dt::F64),
        NumRepr::NpAgree(Ak::Bool) => Some(Dt::Bool),
        _ => None,
    }
}

impl WasmEmitter {
    /// The `--emit-numrepr-trace` row of an element cell.
    fn trace_np(&self, id: &str, span: Span) {
        self.numrepr_trace.borrow_mut().push((
            self.rejection_owner(),
            span.start,
            span.end,
            id.to_string(),
        ));
    }

    /// A channel-E raise of a builtin exception class inside an element cell.
    /// #565: `site` names the generated-raise entry (NumPy's / CPython's class and message for this cell).
    fn np_raise(&self, site: pyths_hir::GenRaise, ctx: &FuncContext, func: &mut Function) {
        self.raise_cell_sites
            .borrow_mut()
            .push((self.rejection_owner(), ctx.in_try()));
        self.emit_generated_raise(site, ctx, func);
    }

    /// Round the f64 on the stack to the nearest f32 (OD3(a): every f32-typed op is computed in
    /// f64 and rounded per op).
    fn emit_round_f32(&self, func: &mut Function) {
        func.instruction(&Instruction::F32DemoteF64);
        func.instruction(&Instruction::F64PromoteF32);
    }

    /// Wrap the i64 on the stack to the dtype width (NumPy's fixed-width result; D6 "wrapped to the
    /// width after EVERY binary and unary op").
    fn emit_wrap_int(&self, d: Dt, func: &mut Function) {
        match d {
            Dt::U8 => {
                func.instruction(&Instruction::I64Const(0xFF));
                func.instruction(&Instruction::I64And);
            }
            Dt::I32 => {
                func.instruction(&Instruction::I32WrapI64);
                func.instruction(&Instruction::I64ExtendI32S);
            }
            _ => {}
        }
    }

    /// The NEP 50 weak-int RANGE CHECK (D.2 / W30): the i64 on the stack (a weak Python int) must
    /// lie in `d`'s range, else `OverflowError` (channel E; NumPy 2's own exception). The value is
    /// left on the stack.
    fn emit_weak_int_range_check(&self, d: Dt, ctx: &FuncContext, func: &mut Function) {
        let (lo, hi) = match d {
            Dt::U8 => (0i64, 255i64),
            Dt::I32 => (i32::MIN as i64, i32::MAX as i64),
            _ => return,
        };
        let t = ctx.ck_i64[3];
        func.instruction(&Instruction::LocalTee(t));
        func.instruction(&Instruction::I64Const(lo));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::LocalGet(t));
        func.instruction(&Instruction::I64Const(hi));
        func.instruction(&Instruction::I64GtS);
        func.instruction(&Instruction::I32Or);
        func.instruction(&Instruction::If(BlockType::Empty));
        self.np_raise(pyths_hir::GenRaise::NpIntRange, ctx, func);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(t)); // the value, back on the stack
    }

    /// Emit `e` (of repr `r`) converted onto `lane` for a cell whose result dtype is `res` (a SINGLE
    /// operand: `math.*`, the non-guarded comparison sides). Two-operand cells go through
    /// `emit_np_operand_pair`, the evaluation-order authority.
    #[allow(clippy::too_many_arguments)]
    fn emit_np_operand(
        &self,
        e: &Expr,
        r: NumRepr,
        lane: Lane,
        res: Dt,
        range_check: bool,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let plan = OperandPlan::new(r, lane, res, range_check, false);
        self.emit_expr(e, ctx, func);
        self.emit_np_operand_settle(&plan, ctx, func);
    }

    /// THE evaluation-order authority of a two-operand element cell (r3 codex B1; every arithmetic
    /// cell, `**` / builtin `pow`, every comparison link): BOTH operands are evaluated, left then
    /// right (CPython's order), before EITHER operand's conversion check runs -- the NEP 50 weak-int
    /// range check (channel E) and the `agreeRefuse` 2^53 guard (channel R) are part of the
    /// OPERATOR, not of the operand. A right operand that mutates a buffer (`n + bump(a, out)`) or
    /// raises (`n + a[5]`) therefore does so before the left operand's check, as in CPython, whose
    /// settlement then writes the buffers back and raises the right class.
    ///
    /// When the left operand has no check site, placing it on its lane raises nothing, so the
    /// evaluation of the right operand follows it unchanged (the byte-identical path). Otherwise the
    /// two RAW values are evaluated first, the right is parked in a scratch local (free: no
    /// sub-expression runs after the two evaluations), the left is checked and converted, and the
    /// right is restored, checked and converted. Every check site is on an i64 value, so a parked
    /// right operand is a raw i64 (when it has a check of its own) or its already-converted lane value.
    #[allow(clippy::too_many_arguments)]
    fn emit_np_operand_pair(
        &self,
        left: &Expr,
        lp: &OperandPlan,
        right: &Expr,
        rp: &OperandPlan,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        if !lp.has_check() || mutant_left_check_before_right() {
            self.emit_expr(left, ctx, func);
            self.emit_np_operand_settle(lp, ctx, func);
            self.emit_expr(right, ctx, func);
            self.emit_np_operand_settle(rp, ctx, func);
            return;
        }
        self.emit_expr(left, ctx, func);
        self.emit_expr(right, ctx, func);
        // park the right operand: raw (an i64 with its own check) or settled (its lane value)
        let park = if rp.has_check() {
            ctx.ck_i64[1]
        } else {
            self.emit_np_operand_settle(rp, ctx, func);
            match rp.lane {
                Lane::I64 => ctx.ck_i64[1],
                Lane::F64 | Lane::F32 => ctx.ck_f64[1],
            }
        };
        func.instruction(&Instruction::LocalSet(park));
        self.emit_np_operand_settle(lp, ctx, func);
        func.instruction(&Instruction::LocalGet(park));
        if rp.has_check() {
            self.emit_np_operand_settle(rp, ctx, func);
        }
    }

    /// The operand's check (if any) and its lane conversion, on the RAW value on the stack:
    ///   * an i32 bool (`Bool` / `Np(bool)` / `NpAgree(bool)`) extends to i64, or converts to f64;
    ///   * a weak `Int` meeting a sub-64 int dtype is range-checked (E); meeting an f32 lane it is
    ///     converted `i64 -> f64 -> f32` (NEP 50, B4);
    ///   * an int element meeting a float lane widens exactly (uint8 / int32) or by
    ///     `roundToDouble` (int64); under the `agreeRefuse` (c)/(d) guard a magnitude past 2^53 is
    ///     channel R BEFORE the conversion (the Python view is exact there, the NumPy view rounds):
    ///     tested on the INTEGER, never on the rounded double;
    ///   * a weak `Float` meeting the f32 lane is rounded to f32 first (NEP 50).
    fn emit_np_operand_settle(&self, p: &OperandPlan, ctx: &FuncContext, func: &mut Function) {
        match (&p.ct, p.lane) {
            (WasmType::I32, Lane::I64) => {
                func.instruction(&Instruction::I64ExtendI32U);
            }
            (WasmType::I32, Lane::F64 | Lane::F32) => {
                func.instruction(&Instruction::F64ConvertI32U);
            }
            (WasmType::I64, Lane::I64) => {
                if p.range_check() {
                    self.emit_weak_int_range_check(p.res, ctx, func);
                }
            }
            (WasmType::I64, Lane::F64) => {
                if p.guard_2p53 {
                    self.emit_i64_2p53_guard(ctx, func);
                }
                func.instruction(&Instruction::F64ConvertI64S);
            }
            (WasmType::I64, Lane::F32) => {
                // `i64 -> f64 -> f32` (NumPy's Python-int -> double -> float32 path, B4)
                func.instruction(&Instruction::F64ConvertI64S);
                self.emit_round_f32(func);
            }
            (WasmType::F64, Lane::F32) => {
                if p.r == NumRepr::Float {
                    self.emit_round_f32(func);
                }
            }
            (WasmType::F64, Lane::F64) => {}
            (ct, lane) => panic!("element operand {ct:?} on lane {lane:?} (the table admitted it)"),
        }
    }

    /// The `agreeRefuse` (c)/(d) magnitude test on the i64 on the stack: `|i| > 2^53` -> channel R. The
    /// value is left on the stack.
    fn emit_i64_2p53_guard(&self, ctx: &FuncContext, func: &mut Function) {
        let t = ctx.ck_i64[3];
        func.instruction(&Instruction::LocalTee(t));
        func.instruction(&Instruction::I64Const(9007199254740992));
        func.instruction(&Instruction::I64GtS);
        func.instruction(&Instruction::LocalGet(t));
        func.instruction(&Instruction::I64Const(-9007199254740992));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::I32Or);
        func.instruction(&Instruction::If(BlockType::Empty));
        self.np_refuse(REFUSE_AGREE, func);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(t)); // the value, back on the stack
    }

    /// A3 dispatch of a binary operator (also every comparison link, `**`, builtin `pow`) with an
    /// element operand: `true` when the element table answered (the cell is emitted, or the
    /// function refused). `and` / `or` are never element cells (the value join, `emit_logic`).
    #[allow(clippy::too_many_arguments)]
    pub(super) fn emit_np_binop(
        &self,
        op: BinOp,
        left: &Expr,
        right: &Expr,
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        if matches!(op, BinOp::And | BinOp::Or) {
            return false;
        }
        let env = CtxEnv { ctx: &*ctx };
        let (l, r) = (self.repr_of(left, &env), self.repr_of(right, &env));
        let Some(cell) = np_binop(op, l, r) else {
            return false;
        };
        let result = match cell {
            Err(reason) => {
                self.refuse_at_emit(reason, func);
                return true;
            }
            Ok(t) => t,
        };
        let id = np_cell_id(tok(op).unwrap_or("matmul"), &[l, r]);
        self.trace_np(&id, span);
        if is_cmp(op) {
            self.emit_np_compare(op, left, l, right, r, ctx, func);
            return true;
        }
        let agree = matches!(result, NumRepr::NpAgree(_));
        let res = dtype_of(result).expect("an arithmetic element cell has a dtype");
        // the `Np(bool)` logical rows (`T + T` is `np.True_`): i32 or/and/xor
        if res == Dt::Bool {
            self.emit_expr(left, ctx, func);
            self.emit_expr(right, ctx, func);
            func.instruction(&match op {
                BinOp::Add | BinOp::BitOr => Instruction::I32Or,
                BinOp::Mul | BinOp::BitAnd => Instruction::I32And,
                BinOp::BitXor => Instruction::I32Xor,
                _ => unreachable!("the table admits only + | * & ^ on np.bool"),
            });
            return true;
        }
        let lane = lane_of(res);
        let rc = res.is_int();
        // `agreeRefuse` (c): an agreement `/` with an int-like operand past 2^53 is channel R, tested on
        // the INTEGER before its conversion to the f64 lane
        let int_like = |x: NumRepr| {
            matches!(
                x,
                NumRepr::Int | NumRepr::Np(Dt::I64) | NumRepr::NpAgree(Ak::I64)
            )
        };
        let g = agree && op == BinOp::Div;
        let lp = OperandPlan::new(l, lane, res, rc, g && int_like(l));
        let rp = OperandPlan::new(r, lane, res, rc, g && int_like(r));
        self.emit_np_operand_pair(left, &lp, right, &rp, ctx, func);
        match lane {
            Lane::I64 => self.emit_np_int_op(op, res, agree, ctx, func),
            Lane::F64 | Lane::F32 => self.emit_np_float_op(op, res, agree, ctx, func),
        }
        true
    }

    /// Channel R with `code`, then trap (never a catchable error, never the twin).
    fn np_refuse(&self, code: i32, func: &mut Function) {
        self.emit_refuse(code, func);
    }

    /// The i64-lane element operator: `[a, b]` on the stack (already widened / range-checked),
    /// leaves the result wrapped to `res`. int64 overflow / zero division / shift wrap are channel R
    /// (OD5(a)); a sub-64 result wraps (D6).
    fn emit_np_int_op(
        &self,
        op: BinOp,
        res: Dt,
        agree: bool,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        let (a, b) = (ctx.ck_i64[0], ctx.ck_i64[1]);
        let wrap_code = if agree {
            REFUSE_AGREE
        } else {
            REFUSE_NP64_WRAP
        };
        let zero_code = if agree {
            REFUSE_AGREE
        } else {
            REFUSE_NP_INT_ZERO_DIV
        };
        let is64 = res == Dt::I64;
        match op {
            BinOp::Add | BinOp::Sub | BinOp::Mul => {
                if is64 {
                    self.with_ovf_as_refuse(
                        wrap_code,
                        |f| match op {
                            BinOp::Add => self.emit_checked_i64_addsub(true, ctx, f),
                            BinOp::Sub => self.emit_checked_i64_addsub(false, ctx, f),
                            _ => self.emit_checked_i64_mul(ctx, f),
                        },
                        func,
                    );
                } else {
                    func.instruction(&match op {
                        BinOp::Add => Instruction::I64Add,
                        BinOp::Sub => Instruction::I64Sub,
                        _ => Instruction::I64Mul,
                    });
                    self.emit_wrap_int(res, func);
                }
            }
            BinOp::BitAnd | BinOp::BitOr | BinOp::BitXor => {
                func.instruction(&match op {
                    BinOp::BitAnd => Instruction::I64And,
                    BinOp::BitOr => Instruction::I64Or,
                    _ => Instruction::I64Xor,
                });
                self.emit_wrap_int(res, func);
            }
            BinOp::FloorDiv | BinOp::Mod => {
                func.instruction(&Instruction::LocalSet(b));
                func.instruction(&Instruction::LocalSet(a));
                // a zero divisor: NumPy returns 0 with a warning -> channel R (`npIntZeroDiv`)
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64Eqz);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.np_refuse(zero_code, func);
                func.instruction(&Instruction::End);
                if is64 && (op == BinOp::FloorDiv || mutant_mod_inherits_min_guard()) {
                    // `i64Min // -1` wraps in NumPy -> R (`np64Wrap`). `i64Min % -1` is 0 exactly in
                    // CPython and NumPy (r3 codex S3): a value row, no guard (`i64.rem_s` gives 0).
                    func.instruction(&Instruction::LocalGet(a));
                    func.instruction(&Instruction::I64Const(i64::MIN));
                    func.instruction(&Instruction::I64Eq);
                    func.instruction(&Instruction::LocalGet(b));
                    func.instruction(&Instruction::I64Const(-1));
                    func.instruction(&Instruction::I64Eq);
                    func.instruction(&Instruction::I32And);
                    func.instruction(&Instruction::If(BlockType::Empty));
                    self.np_refuse(wrap_code, func);
                    func.instruction(&Instruction::End);
                }
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::LocalGet(b));
                // the exact i64 floor division / modulo (CPython's and NumPy's floor semantics);
                // its own zero guard is dead (refused above)
                if op == BinOp::FloorDiv {
                    self.emit_checked_i64_floordiv(ctx, func);
                } else {
                    self.emit_checked_i64_mod(ctx, func);
                }
                self.emit_wrap_int(res, func);
            }
            BinOp::ShiftLeft | BinOp::ShiftRight => {
                self.emit_np_shift(op == BinOp::ShiftLeft, res, agree, ctx, func);
            }
            BinOp::Pow => {
                func.instruction(&Instruction::LocalSet(b));
                func.instruction(&Instruction::LocalSet(a));
                // a negative exponent: `ValueError` ("Integers to negative integer powers are not
                // allowed"), channel E (a weak int against uint8 raised OverflowError already)
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::I64LtS);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.np_raise(pyths_hir::GenRaise::NpNegIntPow, ctx, func);
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::LocalGet(b));
                if is64 {
                    let code = if agree {
                        REFUSE_AGREE
                    } else {
                        REFUSE_NP64_POW_OVERFLOW
                    };
                    self.with_ovf_as_refuse(
                        code,
                        |f| self.emit_checked_i64_pow(false, ctx, f),
                        func,
                    );
                } else {
                    self.emit_wrapping_i64_pow(ctx, func);
                    self.emit_wrap_int(res, func);
                }
            }
            BinOp::Div => unreachable!("`/` is a float-lane cell"),
            _ => unreachable!("the table admits no other int-lane operator"),
        }
    }

    /// `[a, b]` -> `a ** b` by wrapping square-and-multiply (b >= 0 is guaranteed): the sub-64
    /// cells wrap mod 2^width, and i64 wrapping arithmetic preserves the residue mod 2^32 / 2^8.
    fn emit_wrapping_i64_pow(&self, ctx: &FuncContext, func: &mut Function) {
        let (base, exp, acc) = (ctx.pw_i64[0], ctx.pw_i64[1], ctx.pw_i64[2]);
        func.instruction(&Instruction::LocalSet(exp));
        func.instruction(&Instruction::LocalSet(base));
        func.instruction(&Instruction::I64Const(1));
        func.instruction(&Instruction::LocalSet(acc));
        func.instruction(&Instruction::Block(BlockType::Empty));
        func.instruction(&Instruction::Loop(BlockType::Empty));
        func.instruction(&Instruction::LocalGet(exp));
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::BrIf(1));
        // if exp & 1: acc *= base
        func.instruction(&Instruction::LocalGet(exp));
        func.instruction(&Instruction::I64Const(1));
        func.instruction(&Instruction::I64And);
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::I32Eqz);
        func.instruction(&Instruction::If(BlockType::Empty));
        func.instruction(&Instruction::LocalGet(acc));
        func.instruction(&Instruction::LocalGet(base));
        func.instruction(&Instruction::I64Mul);
        func.instruction(&Instruction::LocalSet(acc));
        func.instruction(&Instruction::End);
        // base *= base; exp >>= 1
        func.instruction(&Instruction::LocalGet(base));
        func.instruction(&Instruction::LocalGet(base));
        func.instruction(&Instruction::I64Mul);
        func.instruction(&Instruction::LocalSet(base));
        func.instruction(&Instruction::LocalGet(exp));
        func.instruction(&Instruction::I64Const(1));
        func.instruction(&Instruction::I64ShrU);
        func.instruction(&Instruction::LocalSet(exp));
        func.instruction(&Instruction::Br(0));
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(acc));
    }

    /// The shift cells (requirements §3 D6 "Shift counts"): `[a, b]` on the stack. A count outside
    /// `[0, 64)` is `0` (`<<`) or the sign fill (`>>`) on a sub-64 dtype; on int64 a `<<` count
    /// outside the range, a negative `>>` count or an inexact `<<` is channel R (`np64ShiftWrap`),
    /// and `>>` by 64 or more is the sign fill (a value row). The test is emitted BEFORE the WASM
    /// instruction (which masks the count mod 64).
    fn emit_np_shift(
        &self,
        left: bool,
        res: Dt,
        agree: bool,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        let (a, b, c) = (ctx.ck_i64[0], ctx.ck_i64[1], ctx.ck_i64[2]);
        let code = if agree {
            REFUSE_AGREE
        } else {
            REFUSE_NP64_SHIFT_WRAP
        };
        let is64 = res == Dt::I64;
        func.instruction(&Instruction::LocalSet(b));
        func.instruction(&Instruction::LocalSet(a));
        // in_range = 0 <= b < 64  (unsigned compare: b as u64 < 64)
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Const(64));
        func.instruction(&Instruction::I64LtU);
        func.instruction(&Instruction::If(BlockType::Result(ValType::I64)));
        if left {
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64Shl);
            if is64 {
                // exact iff (a << b) >> b == a (arithmetic shift back)
                func.instruction(&Instruction::LocalTee(c));
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64ShrS);
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::I64Ne);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.np_refuse(code, func);
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::LocalGet(c));
            }
        } else {
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64ShrS);
        }
        func.instruction(&Instruction::Else);
        if is64 && left {
            // a NEGATIVE count is loud; a count >= 64 gives NumPy's 0, which is the exact `a * 2^b`
            // only for `a == 0` (r3 codex S4: the `np64ShiftWrap` predicate, not an unconditional R)
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64Const(0));
            func.instruction(&Instruction::I64LtS);
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::I64Const(0));
            func.instruction(&Instruction::I64Ne);
            func.instruction(&Instruction::I32Or);
            if mutant_shift_zero_base_refused() {
                func.instruction(&Instruction::Drop);
                func.instruction(&Instruction::I32Const(1));
            }
            func.instruction(&Instruction::If(BlockType::Empty));
            self.np_refuse(code, func);
            func.instruction(&Instruction::End);
            func.instruction(&Instruction::I64Const(0));
        } else if left {
            func.instruction(&Instruction::I64Const(0));
        } else {
            if is64 {
                // a NEGATIVE count on int64 `>>` is loud (`np64ShiftWrap`); `>> 64+` is the sign fill
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::I64LtS);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.np_refuse(code, func);
                func.instruction(&Instruction::End);
            }
            // sign fill: a < 0 ? -1 : 0  ==  a >> 63 (arithmetic)
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::I64Const(63));
            func.instruction(&Instruction::I64ShrS);
        }
        func.instruction(&Instruction::End);
        self.emit_wrap_int(res, func);
    }

    /// The f64 / f32-lane element operator: `[a, b]` on the stack as f64 (f32 operands are exactly
    /// representable). Zero division is channel R (`npF64ZeroDiv` / `f32ZeroDiv`, OD5(a)); an f32
    /// result is rounded per op.
    fn emit_np_float_op(
        &self,
        op: BinOp,
        res: Dt,
        agree: bool,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        let f32 = res == Dt::F32;
        let zero_code = if agree {
            REFUSE_AGREE
        } else if f32 {
            REFUSE_F32_ZERO_DIV
        } else {
            REFUSE_NP_F64_ZERO_DIV
        };
        match op {
            BinOp::Add | BinOp::Sub | BinOp::Mul => {
                func.instruction(&match op {
                    BinOp::Add => Instruction::F64Add,
                    BinOp::Sub => Instruction::F64Sub,
                    _ => Instruction::F64Mul,
                });
            }
            BinOp::Div | BinOp::FloorDiv | BinOp::Mod => {
                let (a, b) = (ctx.ck_f64[0], ctx.ck_f64[1]);
                func.instruction(&Instruction::LocalSet(b));
                func.instruction(&Instruction::LocalSet(a));
                // (`agreeRefuse` (c), the 2^53 test, ran on the INTEGER operands in `emit_np_binop`)
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::F64Const(0.0));
                func.instruction(&Instruction::F64Eq);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.np_refuse(zero_code, func);
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::LocalGet(b));
                match op {
                    BinOp::Div => {
                        func.instruction(&Instruction::F64Div);
                    }
                    // CPython's `float_floor_div` / `float_rem` are NumPy's floor semantics on
                    // float64 (its zero guard is dead: refused above)
                    BinOp::FloorDiv => {
                        self.emit_div_cell(super::numrepr::DivCell::FloatFloorDiv, ctx, func)
                    }
                    _ => self.emit_div_cell(super::numrepr::DivCell::FloatMod, ctx, func),
                }
            }
            _ => unreachable!("the table admits no other float-lane operator"),
        }
        if f32 {
            self.emit_round_f32(func);
        }
    }

    /// The comparison cells (requirements §3 D4 / D6 "Comparison cells"): the result is an i32
    /// (`Np(bool)`, or `NpAgree(bool)` for an agreement operand against a weak scalar). The lane is
    /// the dtype NumPy compares in, `cmp_dtype` -- the ONE promotion authority (r1 B1), so:
    ///   * int-like vs int-like: an exact i64 compare (NO range check on a weak int: `u8(5) < 300`);
    ///   * a float64 lane (`promote` / `weak_against` gives float64: any `Np(float64)` side, an
    ///     `Np(float32)` against `Np(int32|int64)`, a weak float against an int element): an f64
    ///     compare after NumPy's conversions (an int side `roundToDouble`);
    ///   * a float32 lane (`Np(float32)` against `Np(float32|uint8|bool)` or a weak scalar): the
    ///     weak scalar / uint8 side is rounded to f32 first (NEP 50), then the f64 compare of two
    ///     exactly-representable f32 values;
    ///   * `agreeRefuse` (d): an `NpAgree(int64)` / weak `Int` side against a weak `Float` /
    ///     `NpAgree(float64)` side with `|i| > 2^53` is channel R (the views can differ there).
    #[allow(clippy::too_many_arguments)]
    fn emit_np_compare(
        &self,
        op: BinOp,
        left: &Expr,
        l: NumRepr,
        right: &Expr,
        r: NumRepr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        use NumRepr::*;
        // the (d) guard: an agreement/weak int side against a WEAK float / agreement float side
        let guard_side = |x: NumRepr, other: NumRepr| {
            matches!(x, NpAgree(Ak::I64) | Int)
                && matches!(other, Float | NpAgree(Ak::F64))
                && (matches!(x, NpAgree(_)) || matches!(other, NpAgree(_)))
        };
        let lane = if mutant_cmp_lane_has_f32() {
            // r1 B1 mutant: the pre-fix ad-hoc predicate (an f32 side present and no float64 side
            // -> the f32 lane, so an int32 / int64 element was rounded to 24 bits)
            let is_floatish =
                |x: NumRepr| matches!(x, Float | Np(Dt::F32) | Np(Dt::F64) | NpAgree(Ak::F64));
            let has_f32 = matches!(l, Np(Dt::F32)) || matches!(r, Np(Dt::F32));
            if is_floatish(l) || is_floatish(r) {
                if has_f32
                    && !matches!(l, Np(Dt::F64) | NpAgree(Ak::F64))
                    && !matches!(r, Np(Dt::F64) | NpAgree(Ak::F64))
                {
                    Lane::F32
                } else {
                    Lane::F64
                }
            } else {
                Lane::I64
            }
        } else {
            lane_of(cmp_dtype(l, r))
        };
        // a guarded side: |i| > 2^53 -> R (agreeRefuse (d)), tested on the integer, then the f64 lane;
        // otherwise a weak Int / Float against the f32 lane is rounded to f32 (NEP 50), an element is
        // as is. Both sides are evaluated before either guard (`emit_np_operand_pair`, r3 B1).
        let plan = |x: NumRepr, other: NumRepr| {
            if guard_side(x, other) {
                OperandPlan::new(x, Lane::F64, Dt::F64, false, true)
            } else {
                let res = match lane {
                    Lane::F32 => Dt::F32,
                    Lane::F64 => Dt::F64,
                    Lane::I64 => Dt::I64,
                };
                OperandPlan::new(x, lane, res, false, false)
            }
        };
        let (lp, rp) = (plan(l, r), plan(r, l));
        self.emit_np_operand_pair(left, &lp, right, &rp, ctx, func);
        let ty = match lane {
            Lane::I64 => WasmType::I64,
            _ => WasmType::F64,
        };
        self.emit_cmp_instr(op, &ty, func);
    }

    /// A3 dispatch of a unary operator with an element operand.
    pub(super) fn emit_np_unaryop(
        &self,
        op: UnaryOp,
        operand: &Expr,
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let x = self.repr_of(operand, &CtxEnv { ctx: &*ctx });
        let Some(cell) = np_unop(op, x) else {
            return false;
        };
        if let Err(reason) = cell {
            self.refuse_at_emit(reason, func);
            return true;
        }
        self.trace_np(
            &np_cell_id(crate::numrepr_table::unop_token(op), &[x]),
            span,
        );
        let d = dtype_of(x).expect("an element operand");
        let agree = matches!(x, NumRepr::NpAgree(_));
        match op {
            UnaryOp::Not => {
                self.emit_expr(operand, ctx, func);
                let ct = super::numrepr::compute_type(x).unwrap();
                self.emit_truthiness(&ct, func);
                func.instruction(&Instruction::I32Eqz);
            }
            UnaryOp::Pos => self.emit_expr(operand, ctx, func),
            UnaryOp::BitNot if d == Dt::Bool => {
                self.emit_expr(operand, ctx, func);
                func.instruction(&Instruction::I32Eqz);
            }
            UnaryOp::BitNot => {
                self.emit_expr(operand, ctx, func);
                func.instruction(&Instruction::I64Const(-1));
                func.instruction(&Instruction::I64Xor);
                self.emit_wrap_int(d, func);
            }
            UnaryOp::Neg if d.is_float() => {
                self.emit_expr(operand, ctx, func);
                super::emit_f64_neg(func);
            }
            UnaryOp::Neg => {
                self.emit_expr(operand, ctx, func);
                if d == Dt::I64 {
                    // `-i64Min` wraps in NumPy -> R
                    let code = if agree {
                        REFUSE_AGREE
                    } else {
                        REFUSE_NP64_WRAP
                    };
                    let a = ctx.ck_i64[0];
                    func.instruction(&Instruction::LocalTee(a));
                    func.instruction(&Instruction::I64Const(i64::MIN));
                    func.instruction(&Instruction::I64Eq);
                    func.instruction(&Instruction::If(BlockType::Empty));
                    self.np_refuse(code, func);
                    func.instruction(&Instruction::End);
                    func.instruction(&Instruction::I64Const(0));
                    func.instruction(&Instruction::LocalGet(a));
                    func.instruction(&Instruction::I64Sub);
                } else {
                    let a = ctx.ck_i64[0];
                    func.instruction(&Instruction::LocalSet(a));
                    func.instruction(&Instruction::I64Const(0));
                    func.instruction(&Instruction::LocalGet(a));
                    func.instruction(&Instruction::I64Sub);
                    self.emit_wrap_int(d, func);
                }
            }
        }
        true
    }

    /// `int(x)` / `float(x)` / `abs(x)` of an element operand (D.10, D.8).
    pub(super) fn emit_np_builtin1(
        &self,
        name: &'static str,
        arg: &Expr,
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let x = self.repr_of(arg, &CtxEnv { ctx: &*ctx });
        let Some(cell) = np_builtin1(name, x) else {
            return false;
        };
        if let Err(reason) = cell {
            self.refuse_at_emit(reason, func);
            return true;
        }
        self.trace_np(&np_cell_id(name, &[x]), span);
        let d = dtype_of(x).expect("an element operand");
        let agree = matches!(x, NumRepr::NpAgree(_));
        self.emit_expr(arg, ctx, func);
        match (name, d) {
            ("int", Dt::Bool) => {
                func.instruction(&Instruction::I64ExtendI32U);
            }
            ("int", d) if d.is_int() => {}
            // the D5 `int(float)` cell: NaN -> ValueError, +-inf -> OverflowError (E), past i64 -> O
            ("int", _) => self.emit_float_to_int_cell(ctx, func),
            ("float", Dt::Bool) => {
                func.instruction(&Instruction::F64ConvertI32U);
            }
            // `float(Np(int d))`: exact for uint8/int32, `roundToDouble` for int64 (= CPython's
            // `float(int)` and NumPy's cast)
            ("float", d) if d.is_int() => {
                func.instruction(&Instruction::F64ConvertI64S);
            }
            ("float", _) => {}
            ("abs", Dt::Bool) => {}
            ("abs", d) if d.is_float() => {
                super::emit_f64_abs(func);
            }
            ("abs", Dt::I64) => {
                // `abs(i64Min)` wraps in NumPy -> R
                let code = if agree {
                    REFUSE_AGREE
                } else {
                    REFUSE_NP64_WRAP
                };
                let a = ctx.ck_i64[0];
                func.instruction(&Instruction::LocalTee(a));
                func.instruction(&Instruction::I64Const(i64::MIN));
                func.instruction(&Instruction::I64Eq);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.np_refuse(code, func);
                func.instruction(&Instruction::End);
                self.emit_i64_abs_select(a, func);
            }
            ("abs", d) => {
                let a = ctx.ck_i64[0];
                func.instruction(&Instruction::LocalSet(a));
                self.emit_i64_abs_select(a, func);
                self.emit_wrap_int(d, func);
            }
            _ => unreachable!(),
        }
        true
    }

    /// `select(x, -x, x >= 0)` of the i64 held in local `a`.
    fn emit_i64_abs_select(&self, a: u32, func: &mut Function) {
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::I64Sub);
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64GeS);
        func.instruction(&Instruction::Select);
    }

    /// `math.f(...)` with an element argument (D7 / D.10): `sqrt` (f64.sqrt with the D5b guard),
    /// `fabs`, `floor` / `ceil` (the C.9 int cell) on the exactly-widened f64 value; everything
    /// else was refused by the table (`crm-pending`).
    pub(super) fn emit_np_math_call(
        &self,
        canonical: &str,
        args: &[Expr],
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let env = CtxEnv { ctx: &*ctx };
        let reprs: Vec<NumRepr> = args.iter().map(|a| self.repr_of(a, &env)).collect();
        let Some(cell) = np_math(canonical, &reprs) else {
            return false;
        };
        if let Err(reason) = cell {
            self.refuse_at_emit(reason, func);
            return true;
        }
        if mutant_element_math_host_import()
            && !matches!(canonical, "sqrt" | "fabs" | "floor" | "ceil")
        {
            return false; // NC-B58: the scalar lowering, on the host import
        }
        self.trace_np(&np_cell_id(&format!("math.{canonical}"), &reprs), span);
        if np_math_agree_guard(canonical, &reprs) && !mutant_floor_agree_f64_route() {
            // r1 B3: `math.floor` / `math.ceil` of an `NpAgree(int64)`. The Python view floors the int
            // EXACTLY; the NumPy view goes through float64 (`np.int64` has no `__floor__`) and rounds
            // past 2^53. One emitted value can be right on both paths only within ±2^53: the
            // `agreeRefuse` guard on the INTEGER (channel R beyond), then the exact integer itself.
            self.emit_expr(&args[0], ctx, func);
            self.emit_i64_2p53_guard(ctx, func);
            return true;
        }
        // the widened f64 value (exact for every dtype but int64, which is `roundToDouble`: CPython's
        // own `float(int)` conversion of the operand, and NumPy's `__float__` route of `np.int64`
        // under `math.floor` / `math.ceil`)
        self.emit_np_operand(&args[0], reprs[0], Lane::F64, Dt::F64, false, ctx, func);
        match canonical {
            "sqrt" => {
                // D5b: a negative argument raises ValueError ("math domain error")
                let x = ctx.ck_f64[0];
                func.instruction(&Instruction::LocalTee(x));
                func.instruction(&Instruction::F64Const(0.0));
                func.instruction(&Instruction::F64Lt);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.np_raise(pyths_hir::GenRaise::MathValueDomain, ctx, func);
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::LocalGet(x));
                func.instruction(&Instruction::F64Sqrt);
            }
            "fabs" => {
                super::emit_f64_abs(func);
            }
            "floor" | "ceil" => {
                func.instruction(&if canonical == "floor" {
                    Instruction::F64Floor
                } else {
                    Instruction::F64Ceil
                });
                self.emit_float_to_int_cell(ctx, func);
            }
            _ => unreachable!("the table refused every other math cell"),
        }
        true
    }

    /// The element STORE cell `a[i] = v` into dtype `dest` (requirements §3 D6 "Stores"). The
    /// value is on the stack in its compute type (`val_ty`), the element address below it; this
    /// emits the guards and the width store.
    ///   * a weak `Int` into an int element: the range check (E); into float64 `roundToDouble`;
    ///     into float32 `i64 -> f64 -> f32` (B4);
    ///   * a weak `Bool` / `Np(bool)`: 0/1;
    ///   * an `Np(int d')` into an int element: the same-kind WRAP (`np.int64(300)` -> uint8 44),
    ///     except an `Np(int64)` outside the int32 range into int32: platform-dependent, R
    ///     (`npUnsafeStore`); into float64 exact / `roundToDouble`; into float32 exact-then-round
    ///     for uint8 / int32 and the DIRECT `f32.convert_i64_s` for int64 (r7 C3);
    ///   * a weak `Float` into an int element (the S2 table): NaN -> ValueError, +-inf or `trunc(v)`
    ///     out of range -> OverflowError (E), else `trunc(v)`;
    ///   * an `Np(float*)` into uint8 / int32: in range `trunc(v)`, else C-cast UB in NumPy -> R
    ///     (`npUnsafeStore`); into int64: the S2 raising table (E); into float32 `roundToF32`.
    pub(super) fn emit_np_store(
        &self,
        dest: ArrayDtype,
        from: NumRepr,
        val_ty: &WasmType,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        use NumRepr::*;
        let d = Dt::of_array_dtype(dest);
        let src = match from {
            NpAgree(Ak::I64) => Np(Dt::I64),
            NpAgree(Ak::F64) => Np(Dt::F64),
            NpAgree(Ak::Bool) => Np(Dt::Bool),
            NonNum | Mixed => NumRepr::of_wasm_type(val_ty),
            other => other,
        };
        match d {
            Dt::U8 | Dt::I32 | Dt::I64 => {
                match src {
                    Bool | Np(Dt::Bool) => {
                        func.instruction(&Instruction::I64ExtendI32U);
                    }
                    Int => self.emit_weak_int_range_check(
                        if d == Dt::I64 { Dt::I64 } else { d },
                        ctx,
                        func,
                    ),
                    Np(Dt::I64) if d == Dt::I32 => {
                        // outside the int32 range: platform-dependent (Windows raises) -> R
                        let t = ctx.ck_i64[3];
                        func.instruction(&Instruction::LocalTee(t));
                        func.instruction(&Instruction::I64Const(i32::MIN as i64));
                        func.instruction(&Instruction::I64LtS);
                        func.instruction(&Instruction::LocalGet(t));
                        func.instruction(&Instruction::I64Const(i32::MAX as i64));
                        func.instruction(&Instruction::I64GtS);
                        func.instruction(&Instruction::I32Or);
                        func.instruction(&Instruction::If(BlockType::Empty));
                        self.np_refuse(REFUSE_NP_UNSAFE_STORE, func);
                        func.instruction(&Instruction::End);
                        func.instruction(&Instruction::LocalGet(t)); // the value, back on the stack
                    }
                    Np(s) if s.is_int() => {}
                    Float | Np(Dt::F32) | Np(Dt::F64) => {
                        self.emit_float_into_int_elem(d, src == Float, ctx, func);
                    }
                    _ => unreachable!("np_store admitted the row"),
                }
                // the width-narrowing store (`i32.wrap_i64` / `i32.store8`: NumPy's same-kind wrap)
                super::emit_array_elem_store(dest, func);
            }
            Dt::F64 => {
                match src {
                    Bool | Np(Dt::Bool) => {
                        func.instruction(&Instruction::F64ConvertI32U);
                    }
                    Int | Np(Dt::U8) | Np(Dt::I32) | Np(Dt::I64) => {
                        func.instruction(&Instruction::F64ConvertI64S);
                    }
                    _ => {}
                }
                super::emit_array_elem_store(dest, func);
            }
            Dt::F32 => {
                match src {
                    Bool | Np(Dt::Bool) => {
                        func.instruction(&Instruction::F32ConvertI32U);
                    }
                    // the weak Python int and the sub-64 elements: `i64 -> f64 -> f32` (exact
                    // through f64 for uint8 / int32; NumPy's double route for the Python int, B4)
                    Int | Np(Dt::U8) | Np(Dt::I32) => {
                        func.instruction(&Instruction::F64ConvertI64S);
                        func.instruction(&Instruction::F32DemoteF64);
                    }
                    // r7 C3: NumPy's C cast of an int64 ELEMENT rounds DIRECTLY
                    Np(Dt::I64) => {
                        func.instruction(&Instruction::F32ConvertI64S);
                    }
                    _ => {
                        func.instruction(&Instruction::F32DemoteF64);
                    }
                }
                func.instruction(&Instruction::F32Store(MemArg {
                    offset: 0,
                    align: 2,
                    memory_index: 0,
                }));
            }
            Dt::Bool => unreachable!("no bool arrays"),
        }
    }

    /// A float (f64 on the stack) into an int element of dtype `d`: `weak` = a Python float (the
    /// S2 raising table, channel E); otherwise an `Np(float*)` (uint8 / int32: UB rows refused
    /// through R; int64: the same raising table). Leaves the truncated i64.
    fn emit_float_into_int_elem(&self, d: Dt, weak: bool, ctx: &FuncContext, func: &mut Function) {
        let (lo, hi) = match d {
            Dt::U8 => (0.0f64, 255.0f64),
            Dt::I32 => (i32::MIN as f64, i32::MAX as f64),
            _ => (-9223372036854775808.0f64, 9223372036854775807.0f64),
        };
        let raising = weak || d == Dt::I64;
        let x = ctx.ck_f64[0];
        func.instruction(&Instruction::LocalTee(x));
        // NaN: ValueError (raising rows) / R (the uint8 / int32 UB rows of an np.float)
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Ne);
        func.instruction(&Instruction::If(BlockType::Empty));
        if raising {
            self.np_raise(pyths_hir::GenRaise::FloatNanToInt, ctx, func);
        } else {
            self.np_refuse(REFUSE_NP_UNSAFE_STORE, func);
        }
        func.instruction(&Instruction::End);
        // trunc(v) outside [lo, hi] or +-inf: OverflowError / R. `trunc(v) > hi` iff `v >= hi + 1`
        // (exact: 256, 2^31, 2^63 are doubles) and `trunc(v) < lo` iff `v <= lo - 1` for uint8 / int32
        // (exact doubles) and iff `v < lo` for int64 (`-2^63` is a double; `-2^63 - 1` is not, and no double
        // lies strictly between `-2^63 - 1` and `-2^63`).
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Const(hi + 1.0));
        func.instruction(&Instruction::F64Ge);
        func.instruction(&Instruction::LocalGet(x));
        if d == Dt::I64 {
            func.instruction(&Instruction::F64Const(lo));
            func.instruction(&Instruction::F64Lt);
        } else {
            func.instruction(&Instruction::F64Const(lo - 1.0));
            func.instruction(&Instruction::F64Le);
        }
        func.instruction(&Instruction::I32Or);
        func.instruction(&Instruction::If(BlockType::Empty));
        if raising {
            self.np_raise(pyths_hir::GenRaise::NpFloatStoreRange, ctx, func);
        } else {
            self.np_refuse(REFUSE_NP_UNSAFE_STORE, func);
        }
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::I64TruncSatF64S);
    }

    /// Run `emit` with every `__ovf` the checked i64 primitives would set turned into a channel-R
    /// refusal with `code` (OD5(a): int64 overflow REFUSES, never channel O).
    fn with_ovf_as_refuse(&self, code: i32, emit: impl FnOnce(&mut Function), func: &mut Function) {
        let prev = self.ovf_as_refuse.replace(code);
        emit(func);
        self.ovf_as_refuse.set(prev);
    }

    /// The typed-check refusal of an element cell (requirements §3 D6): the Refuse rows of the
    /// element table, the index lane and the agreement-bool positions, decided BEFORE emission.
    pub(super) fn np_cell_refusal(&self, e: &Expr, ctx: &FuncContext) -> Option<String> {
        let env = CtxEnv { ctx };
        match &e.kind {
            ExprKind::BinOp { left, op, right } if !matches!(op, BinOp::And | BinOp::Or) => {
                let (l, r) = (self.repr_of(left, &env), self.repr_of(right, &env));
                match np_binop(*op, l, r) {
                    Some(Err(why)) => Some(why),
                    _ => None,
                }
            }
            ExprKind::Compare { left, comparisons } => {
                let mut prev = self.repr_of(left, &env);
                for (op, rhs) in comparisons {
                    let r = self.repr_of(rhs, &env);
                    if let Some(Err(why)) = np_binop(*op, prev, r) {
                        return Some(why);
                    }
                    prev = r;
                }
                None
            }
            ExprKind::UnaryOp { op, operand } => match np_unop(*op, self.repr_of(operand, &env)) {
                Some(Err(why)) => Some(why),
                _ => None,
            },
            ExprKind::Subscript { value, index, .. } => {
                // the index lane; a 2-D tuple index checks each axis. An ARRAY base (`a[i]`, `a[i, j]`,
                // the inner `a[i]` of `a[i][j]`) takes the exact Array index lane (r1 S1: a Python
                // `bool` is a MASK there); a list / tuple / dict base keeps CPython's `lst[True]`.
                let array_base = matches!(self.expr_type(value, ctx), WasmType::PtrArray { .. })
                    || self.array_2d_index(value, index, ctx).is_some();
                let idx: Vec<&Expr> = match &index.kind {
                    ExprKind::Tuple(elts) => elts.iter().collect(),
                    _ => vec![index.as_ref()],
                };
                for i in idx {
                    let r = self.repr_of(i, &env);
                    let ok = if array_base {
                        np_array_index_ok(r)
                    } else {
                        np_index_ok(r)
                    };
                    if let Err(why) = ok {
                        return Some(why);
                    }
                }
                None
            }
            ExprKind::Call { func, args, .. } => {
                let reprs: Vec<NumRepr> = args.iter().map(|a| self.repr_of(a, &env)).collect();
                match &func.kind {
                    ExprKind::Name(name) => {
                        let user_shadow = self.user_def_names.contains(name.as_str())
                            || ctx.get_local(name).is_some();
                        if user_shadow {
                            return None;
                        }
                        match name.as_str() {
                            "int" | "float" | "abs" if reprs.len() == 1 => match np_builtin1(name, reprs[0]) {
                                Some(Err(why)) => Some(why),
                                _ => None,
                            },
                            "pow" if reprs.len() == 2 && !self.math_aliases.contains_key("pow") => {
                                match np_binop(BinOp::Pow, reprs[0], reprs[1]) {
                                    Some(Err(why)) => Some(why),
                                    _ => None,
                                }
                            }
                            "pow" if reprs.iter().any(|r| r.is_element()) => Some(
                                "[#493b element cell np:pow] a 3-argument `pow` with a NumPy operand raises \
                                 TypeError (cpython-typeerror); function stays on the CPython/JS path"
                                    .into(),
                            ),
                            "range" if reprs.iter().any(|r| r.is_element()) => {
                                reprs.iter().find_map(|r| np_index_ok(*r).err())
                            }
                            "len" => None,
                            other => match self.math_aliases.get(other) {
                                Some(canonical) => match np_math(canonical, &reprs) {
                                    Some(Err(why)) => Some(why),
                                    _ => None,
                                },
                                None => None,
                            },
                        }
                    }
                    ExprKind::Attribute { value, attr, .. } => {
                        if matches!(&value.kind, ExprKind::Name(m) if m == "math") {
                            match np_math(attr, &reprs) {
                                Some(Err(why)) => Some(why),
                                _ => None,
                            }
                        } else {
                            None
                        }
                    }
                    _ => None,
                }
            }
            _ => None,
        }
    }
}
