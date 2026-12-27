//! #515 r4 — THE operator-lowering table: the ONE authority on which operator expressions have a
//! CPython-correct WASM lowering.
//!
//! r1–r3 each found, by hand, a new arm of one class: an ADMITTED construct whose lowering is not
//! CPython's value. The operator arm of that class was the emitter's `_ => {}` / identity fallbacks
//! (`~2.5` returned 2.5; `x & 1` on a float, `n @ 2`, `k <<= n` pushed both operands and emitted no
//! operation, so the RIGHT operand came back as the result). Admission and emission now read THIS
//! table, keyed by the operator site and the operand classes of the lowering's WASM types
//! (`expr_type`, the one view both sides dispatch on):
//!
//!   * admission (`WasmEmitter::op_table_check`, both the live and the frozen lane) refuses a
//!     function holding any operator expression whose row is `Err`;
//!   * the emitter's operator entry points (`emit_binop`, `emit_unaryop`, `emit_comparison_op` — every
//!     chained-compare link goes through it — and the name `AugAssign` lowering) call `op_cell`
//!     first and `refuse_at_emit` the `Err` reason; the operator primitives below them have no
//!     fallback arm that emits nothing.
//!
//! The agreement of table and emitter is a TEST (`err_propagation_controls::
//! spot_515_r4_op_table_agrees_with_the_emitter`: every row over {bool, int, float} force-emitted
//! with admission bypassed), and the CPython value of every `Ok` row is the generated net's
//! (`tests/differential/wasm_net`, families `binop` / `unop` / `augop`).

use pyths_syntax::operators::{BinOp, UnaryOp};

use crate::types::WasmType;

/// The operand class of an operator operand, from the lowering's WASM type.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Opnd {
    /// `i32` (a Python `bool`; every other i32-shaped value has its own `WasmType`).
    Bool,
    /// `i64` (a Python `int`).
    Int,
    /// `f64` (a Python `float`).
    Float,
    /// `Ptr` (a Python `str`).
    Str,
    /// `PtrList` (a Python `list`).
    List,
    /// A tuple, dict, closure, array or f32 storage value: no operator lowering takes one.
    Other,
}

impl Opnd {
    pub const NUMERIC: [Opnd; 3] = [Opnd::Bool, Opnd::Int, Opnd::Float];
    /// Every operand class (the exhaustive iteration the G2 generator derives its obligations
    /// from; `all_is_exhaustive` below is the compile-time guard).
    pub const ALL: [Opnd; 6] = [
        Opnd::Bool,
        Opnd::Int,
        Opnd::Float,
        Opnd::Str,
        Opnd::List,
        Opnd::Other,
    ];

    pub fn of(t: &WasmType) -> Opnd {
        match t {
            WasmType::I32 => Opnd::Bool,
            WasmType::I64 => Opnd::Int,
            WasmType::F64 => Opnd::Float,
            WasmType::Ptr => Opnd::Str,
            WasmType::PtrList(_) => Opnd::List,
            WasmType::F32
            | WasmType::OptStr
            | WasmType::PtrDict(_, _)
            | WasmType::PtrTuple(_)
            | WasmType::PtrClosure { .. }
            | WasmType::PtrArray { .. } => Opnd::Other,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Opnd::Bool => "bool",
            Opnd::Int => "int",
            Opnd::Float => "float",
            Opnd::Str => "str",
            Opnd::List => "list",
            Opnd::Other => "container",
        }
    }

    fn is_num(self) -> bool {
        matches!(self, Opnd::Bool | Opnd::Int | Opnd::Float)
    }

    /// `bool` or `int`: the operands of the integer-only operators.
    fn is_integral(self) -> bool {
        matches!(self, Opnd::Bool | Opnd::Int)
    }
}

/// An operator site. An augmented `t op= v` is `Binary(op)` over (type of `t`, type of `v`); a
/// chained-comparison link is `Binary(cmp)` over (previous operand, next operand).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OpSite {
    Unary(UnaryOp),
    Binary(BinOp),
}

/// The lowering a row HAS (each names the emitter arm that implements it).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OpCell {
    /// Arithmetic / bitwise / shift on the promoted numeric type (`emit_binop`'s arms, the
    /// division-family cells, the checked i64 primitives, `pow`), or unary `-`/`+`/`~` of an
    /// int / `-`/`+` of a float.
    Numeric,
    /// `&` `|` `^` of two bools: a bool (`emit_binop`, #493a C.12).
    BoolBits,
    /// `-b` `+b` `~b` of a bool: an int (`emit_unaryop`, #493a C.12).
    BoolUnary,
    /// `not x`: the truthiness authority (every operand class).
    Truth,
    /// `and` / `or`: `emit_logic` (the value-mode rules stay in the typed check).
    Logic,
    /// The six comparisons on two numbers (exact int/float, #493a C.1).
    NumCompare,
    /// `str + str`.
    StrConcat,
    /// `str == str`, `str != str`.
    StrEq,
    /// A.4 A4-O: `<` `<=` `>` `>=` of two `str` (UTF-8 byte order = code-point order, `str_ops::H::Cmp`).
    StrCompare,
    /// A.4 A4-O: `str * n`, `n * str` (n an int or a bool).
    StrRepeat,
    /// A.4 A4-O: `x in c` / `x not in c` with a `str` left operand and a `str` / list / tuple container (the typed
    /// str checker admits only `str`, `list[str]` and `tuple[str, ...]` containers; a kernel has no dict or set).
    /// (`x is None` / `x is not None` on a str kind — plan O-9 — is NOT a row: the table is keyed on operand
    /// classes and cannot spell the `None` literal, so that one form is the typed str checker's,
    /// `str_ops::str_is_none_form`; every other `is` pair keeps its no-lowering row below.)
    StrIn,
    /// `list * n`, `n * list` (n an int or a bool).
    ListRepeat,
    /// The six comparisons on two lists (#487).
    ListCompare,
}

/// The operator's source spelling (the reason text).
pub fn op_symbol(site: OpSite) -> &'static str {
    match site {
        OpSite::Unary(op) => match op {
            UnaryOp::Neg => "-",
            UnaryOp::Pos => "+",
            UnaryOp::Not => "not",
            UnaryOp::BitNot => "~",
        },
        OpSite::Binary(op) => match op {
            BinOp::Add => "+",
            BinOp::Sub => "-",
            BinOp::Mul => "*",
            BinOp::Div => "/",
            BinOp::FloorDiv => "//",
            BinOp::Mod => "%",
            BinOp::Pow => "**",
            BinOp::MatMul => "@",
            BinOp::Eq => "==",
            BinOp::NotEq => "!=",
            BinOp::Lt => "<",
            BinOp::LtEq => "<=",
            BinOp::Gt => ">",
            BinOp::GtEq => ">=",
            BinOp::And => "and",
            BinOp::Or => "or",
            BinOp::In => "in",
            BinOp::NotIn => "not in",
            BinOp::Is => "is",
            BinOp::IsNot => "is not",
            BinOp::BitAnd => "&",
            BinOp::BitOr => "|",
            BinOp::BitXor => "^",
            BinOp::ShiftLeft => "<<",
            BinOp::ShiftRight => ">>",
            BinOp::NullishCoalesce => "??",
            BinOp::Pipeline => "|>",
        },
    }
}

/// The pinned reason of a row with no lowering. Every reason carries the `[515 op-table]` tag, the
/// operator and the operand classes, so a control can pin the exact row that refused.
pub fn no_lowering_reason(site: OpSite, l: Opnd, r: Option<Opnd>) -> String {
    let what = match (site, r) {
        (OpSite::Unary(_), _) | (_, None) => {
            format!("unary `{}` of a {}", op_symbol(site), l.name())
        }
        (OpSite::Binary(_), Some(r)) => {
            format!("`{}` of ({}, {})", op_symbol(site), l.name(), r.name())
        }
    };
    format!(
        "[515 op-table] {what} has no WASM lowering (CPython computes it or raises TypeError); the \
         function stays on the CPython/JS path"
    )
}

/// THE table. `Ok(cell)`: a CPython-correct lowering exists (the emitter arm `cell`); `Err`: none
/// does, with the row's pinned reason. `r` is `None` exactly for a unary site.
pub fn op_cell(site: OpSite, l: Opnd, r: Option<Opnd>) -> Result<OpCell, String> {
    let none = || Err(no_lowering_reason(site, l, r));
    match site {
        OpSite::Unary(op) => match (op, l) {
            (UnaryOp::Not, _) => Ok(OpCell::Truth),
            (UnaryOp::Neg | UnaryOp::Pos | UnaryOp::BitNot, Opnd::Bool) => Ok(OpCell::BoolUnary),
            (UnaryOp::Neg | UnaryOp::Pos | UnaryOp::BitNot, Opnd::Int) => Ok(OpCell::Numeric),
            (UnaryOp::Neg | UnaryOp::Pos, Opnd::Float) => Ok(OpCell::Numeric),
            // `~2.5`: CPython TypeError (the emitter returned the operand unchanged).
            _ => none(),
        },
        OpSite::Binary(op) => {
            let Some(r) = r else {
                return none();
            };
            let num = l.is_num() && r.is_num();
            match op {
                BinOp::And | BinOp::Or => Ok(OpCell::Logic),
                BinOp::Add if num => Ok(OpCell::Numeric),
                BinOp::Add if l == Opnd::Str && r == Opnd::Str => Ok(OpCell::StrConcat),
                BinOp::Sub | BinOp::Div | BinOp::FloorDiv | BinOp::Mod | BinOp::Pow if num => {
                    Ok(OpCell::Numeric)
                }
                BinOp::Mul if num => Ok(OpCell::Numeric),
                BinOp::Mul
                    if (l == Opnd::List && r.is_integral())
                        || (r == Opnd::List && l.is_integral()) =>
                {
                    Ok(OpCell::ListRepeat)
                }
                BinOp::BitAnd | BinOp::BitOr | BinOp::BitXor
                    if l == Opnd::Bool && r == Opnd::Bool =>
                {
                    Ok(OpCell::BoolBits)
                }
                // A float operand has no bitwise / shift lowering (CPython TypeError).
                BinOp::BitAnd
                | BinOp::BitOr
                | BinOp::BitXor
                | BinOp::ShiftLeft
                | BinOp::ShiftRight
                    if l.is_integral() && r.is_integral() =>
                {
                    Ok(OpCell::Numeric)
                }
                BinOp::Eq | BinOp::NotEq | BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq
                    if num =>
                {
                    Ok(OpCell::NumCompare)
                }
                BinOp::Eq | BinOp::NotEq if l == Opnd::Str && r == Opnd::Str => Ok(OpCell::StrEq),
                BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq
                    if l == Opnd::Str && r == Opnd::Str =>
                {
                    Ok(OpCell::StrCompare)
                }
                BinOp::Mul
                    if (l == Opnd::Str && r.is_integral())
                        || (r == Opnd::Str && l.is_integral()) =>
                {
                    Ok(OpCell::StrRepeat)
                }
                BinOp::In | BinOp::NotIn
                    if l == Opnd::Str && matches!(r, Opnd::Str | Opnd::List | Opnd::Other) =>
                {
                    Ok(OpCell::StrIn)
                }
                BinOp::Eq | BinOp::NotEq | BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq
                    if l == Opnd::List && r == Opnd::List =>
                {
                    Ok(OpCell::ListCompare)
                }
                // `@` (no numeric matmul exists), membership / identity / `??` / `|>` (HIR refuses
                // them first), and every other container combination.
                _ => none(),
            }
        }
    }
}

/// Every unary operator, every binary operator: the exhaustive enumeration the agreement test
/// and the net's generators walk (a new operator variant is a compile error in `op_symbol`).
pub const UNARY_OPS: [UnaryOp; 4] = [UnaryOp::Neg, UnaryOp::Pos, UnaryOp::Not, UnaryOp::BitNot];
pub const BINARY_OPS: [BinOp; 27] = [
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

#[cfg(test)]
mod tests {
    use super::*;

    /// `Opnd::ALL` lists every variant: a new variant is a compile error HERE (non-exhaustive match).
    #[test]
    fn all_is_exhaustive() {
        for o in Opnd::ALL {
            match o {
                Opnd::Bool | Opnd::Int | Opnd::Float | Opnd::Str | Opnd::List | Opnd::Other => {}
            }
        }
        assert_eq!(Opnd::ALL.len(), 6);
        let rows: Vec<&str> = table_json_lines();
        assert_eq!(rows.len(), UNARY_OPS.len() * 6 + BINARY_OPS.len() * 36);
        for r in &rows {
            serde_json::from_str::<serde_json::Value>(r).expect("every table row is valid JSON");
        }
    }

    fn table_json_lines() -> Vec<&'static str> {
        Box::leak(crate::optable_dump::table_json().into_boxed_str())
            .lines()
            .collect()
    }

    #[test]
    fn the_reported_arms_have_no_row() {
        let f = Opnd::Float;
        assert!(op_cell(OpSite::Unary(UnaryOp::BitNot), f, None).is_err());
        for op in [
            BinOp::BitAnd,
            BinOp::BitOr,
            BinOp::BitXor,
            BinOp::ShiftLeft,
            BinOp::ShiftRight,
        ] {
            for (l, r) in [(f, Opnd::Int), (Opnd::Int, f), (f, f), (Opnd::Bool, f)] {
                assert!(
                    op_cell(OpSite::Binary(op), l, Some(r)).is_err(),
                    "{op:?} {l:?} {r:?}"
                );
            }
        }
        for l in Opnd::NUMERIC {
            for r in Opnd::NUMERIC {
                assert!(op_cell(OpSite::Binary(BinOp::MatMul), l, Some(r)).is_err());
            }
        }
    }

    #[test]
    fn every_reason_names_its_row() {
        let r = op_cell(OpSite::Binary(BinOp::BitAnd), Opnd::Float, Some(Opnd::Int)).unwrap_err();
        assert!(
            r.contains("[515 op-table] `&` of (float, int) has no WASM lowering"),
            "{r}"
        );
        let r = op_cell(OpSite::Unary(UnaryOp::BitNot), Opnd::Float, None).unwrap_err();
        assert!(
            r.contains("[515 op-table] unary `~` of a float has no WASM lowering"),
            "{r}"
        );
    }
}
