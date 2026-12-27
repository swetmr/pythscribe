//! #493a A3 (A-M3b, plan 4.1 / 4.1b) — THE scalar operator / builtin semantics table.
//!
//! `op(op, NumRepr…) → (result repr, lowering, guards, channel, loud kinds) | Refuse`, a TOTAL
//! matrix over the admitted scalar alphabet: every binary and unary operator, every builtin the
//! WASM admission whitelist names (and the C.16 builtins it refuses), and every `MATH_FUNCTIONS`
//! entry, each over every `{Bool, Int, Float}` operand tuple of its arity. Every entry carries a
//! STABLE cell id (`add(Int,Int)`, `truediv(Bool,Int)`, `math.sqrt(Float)`, …): the loud-row
//! licence (`loud_rows.json`), the `--emit-numrepr-trace` node map, the coverage ledger of the V2
//! PBT, the expected-cell pin (`tests/pythscribe/numrepr_expected_cells.json`) and the data-engine
//! spine's engine-op table (contract gap G-A2: every engine row names one of these ids) all key on
//! it.
//!
//! The emitter's scalar entry points (`emit_binop`, `emit_comparison_op` — every chained-compare
//! link — `emit_list_compare`'s element compare, `emit_unaryop`, the builtin arms of `emit_call`,
//! `emit_math_call`) LOOK UP the cell and dispatch on its `lowering`; `repr_of` (A1) reads the
//! cell's `result`. So the table is the one place a scalar operator's result repr and lowering are
//! decided. The table is pure data (no emitter state): it is dumped machine-readably by the hidden
//! `pyths numrepr-table` subcommand (`table_json`, `table_text`, `loud_rows_json`), which the
//! committed `verification/numrepr-table.txt` and `tests/pythscribe/loud_rows.json` are generated
//! from and checked against (drift = RED).
//!
//! Operand reprs are the lowering's: `Bool` (i32 0/1), `Int` (i64), `Float` (f64). A `Mixed` or
//! non-numeric operand never reaches the table (A2 refuses `Mixed`; the #515 operator table and
//! the container arms answer for strings / lists).

use std::collections::HashMap;
use std::sync::OnceLock;

use crate::types::WasmType;

/// A scalar operand / result representation (the #493a lattice's numeric points).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Sc {
    Bool,
    Int,
    Float,
}

impl Sc {
    pub const ALL: [Sc; 3] = [Sc::Bool, Sc::Int, Sc::Float];

    pub fn name(self) -> &'static str {
        match self {
            Sc::Bool => "Bool",
            Sc::Int => "Int",
            Sc::Float => "Float",
        }
    }

    /// The repr of a lowering value type (`None` for a pointer / container type).
    pub fn of_wasm(t: &WasmType) -> Option<Sc> {
        match t {
            WasmType::I32 => Some(Sc::Bool),
            WasmType::I64 => Some(Sc::Int),
            WasmType::F64 => Some(Sc::Float),
            _ => None,
        }
    }

    pub fn wasm(self) -> WasmType {
        match self {
            Sc::Bool => WasmType::I32,
            Sc::Int => WasmType::I64,
            Sc::Float => WasmType::F64,
        }
    }
}

/// The failure channel a guard uses (requirements §2).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Channel {
    /// E: CPython raises this class here (`__err_code`).
    E,
    /// O: an exact `Int` result outside i64 (`__ovf`; the exact twin / pip `OverflowError`).
    O,
    /// R: a value WASM will not compute and the twin is not exact either (`__refuse`).
    R,
    /// The NEW-C trap set (int `//`/`%` by zero, a list subscript out of range).
    Trap,
}

impl Channel {
    pub fn name(self) -> &'static str {
        match self {
            Channel::E => "E",
            Channel::O => "O",
            Channel::R => "R",
            Channel::Trap => "trap",
        }
    }
}

/// THE loud-predicate family (requirements §2 "Loud rows"). Each kind has exactly one channel
/// (`channel`); the predicate itself lives in `loud_pred` below and, for the harness, in
/// `tests/pythscribe/loud_pred.py` — both bound to `tests/pythscribe/loud_pred_witnesses.json`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum LoudKind {
    /// CPython's outcome is an `int` outside `[-2^63, 2^63)`.
    OI64,
    /// `/` on Int/Bool operands, divisor non-zero, `|a| > 2^53` or `|b| > 2^53`.
    ODiv2p53,
    /// `**` on Int/Bool operands, `b < 0` and `a != 0` (CPython returns a float).
    OIntNegPow,
    /// CPython's outcome is a `complex`.
    ComplexResult,
    /// int `//`/`%` by zero, or a list subscript out of range (NEW-C).
    TNewC,
}

impl LoudKind {
    pub const ALL: [LoudKind; 5] = [
        LoudKind::OI64,
        LoudKind::ODiv2p53,
        LoudKind::OIntNegPow,
        LoudKind::ComplexResult,
        LoudKind::TNewC,
    ];

    pub fn name(self) -> &'static str {
        match self {
            LoudKind::OI64 => "oI64",
            LoudKind::ODiv2p53 => "oDiv2p53",
            LoudKind::OIntNegPow => "oIntNegPow",
            LoudKind::ComplexResult => "complexResult",
            LoudKind::TNewC => "tNewC",
        }
    }

    /// `chanOfLoud`.
    pub fn channel(self) -> Channel {
        match self {
            LoudKind::OI64 | LoudKind::ODiv2p53 | LoudKind::OIntNegPow => Channel::O,
            LoudKind::ComplexResult => Channel::R,
            LoudKind::TNewC => Channel::Trap,
        }
    }
}

/// A value of a loud-predicate witness: the INPUT operands and CPython's REAL outcome.
#[derive(Clone, Debug, PartialEq)]
pub enum PyVal {
    Int(i128),
    /// An int outside i128 (only its sign matters to the predicates).
    BigInt(i8),
    Float(f64),
    Bool(bool),
    Complex,
}

/// CPython's outcome at a point: a value, or the raised exception class.
#[derive(Clone, Debug, PartialEq)]
pub enum PyOutcome {
    Value(PyVal),
    Raised(String),
}

fn int_of(v: &PyVal) -> Option<i128> {
    match v {
        PyVal::Int(i) => Some(*i),
        PyVal::Bool(b) => Some(*b as i128),
        // An int outside i128 keeps its SIGN, saturated: every predicate compares an int only with
        // 0, +-2^53 and the i64 bounds, so the saturated value answers exactly as the real one (the
        // Python copy's arbitrary-precision `_int`; review m3b r1 S1, the cross-copy differential).
        PyVal::BigInt(s) => Some(if *s < 0 { i128::MIN + 1 } else { i128::MAX }),
        _ => None,
    }
}

/// The loud kinds whose predicate holds at one evaluation, in `LoudKind::ALL` order: the Rust
/// side of the cross-copy differential against `tests/pythscribe/loud_pred.py::holding_kinds`
/// (`pyths numrepr-table --format loud-eval`, review m3b r1 S1).
pub fn holding_kinds(op: &str, args: &[PyVal], outcome: &PyOutcome) -> Vec<&'static str> {
    LoudKind::ALL
        .into_iter()
        .filter(|k| loud_pred(*k, op, args, outcome))
        .map(LoudKind::name)
        .collect()
}

/// `loudPred k op args outcome` — the ONE predicate family (the Rust copy; the harness copy is
/// `tests/pythscribe/loud_pred.py`, both checked against `loud_pred_witnesses.json`).
pub fn loud_pred(k: LoudKind, op: &str, args: &[PyVal], outcome: &PyOutcome) -> bool {
    const TWO53: i128 = 1 << 53;
    let int_args: Option<Vec<i128>> = args.iter().map(int_of).collect();
    match k {
        LoudKind::OI64 => match outcome {
            PyOutcome::Value(PyVal::Int(n)) => *n < -(1i128 << 63) || *n >= (1i128 << 63),
            PyOutcome::Value(PyVal::BigInt(_)) => true,
            _ => false,
        },
        LoudKind::ODiv2p53 => {
            op == "truediv"
                && matches!(int_args.as_deref(), Some([a, b]) if *b != 0 && (a.abs() > TWO53 || b.abs() > TWO53))
        }
        LoudKind::OIntNegPow => {
            op == "pow" && matches!(int_args.as_deref(), Some([a, b]) if *b < 0 && *a != 0)
        }
        LoudKind::ComplexResult => matches!(outcome, PyOutcome::Value(PyVal::Complex)),
        LoudKind::TNewC => {
            (matches!(op, "floordiv" | "mod") && matches!(int_args.as_deref(), Some([_, 0])))
                || (matches!(op, "subscript" | "subscript_store")
                    && matches!(outcome, PyOutcome::Raised(c) if c == "IndexError"))
        }
    }
}

/// The lowering a cell HAS: each names the emitter arm that implements it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Lowering {
    /// Checked i64 `+ - *` (`__ovf` on overflow, #358).
    IntChecked,
    /// i64 `& | ^`.
    IntBits,
    /// Checked i64 `<<` / `>>`; a negative count raises ValueError (E).
    IntShift,
    /// Exact i64 floor `//` (a zero divisor traps: NEW-C; `i64::MIN // -1` is channel O).
    IntFloorDiv,
    /// Exact i64 floor `%` (a zero divisor traps: NEW-C).
    IntMod,
    /// Exact i64 `**` (square-and-multiply over checked muls); `0 ** -k` raises
    /// ZeroDivisionError (E); any other negative exponent is channel O (`oIntNegPow`).
    IntPow,
    /// f64 `+ - *` (IEEE; an Int/Bool operand converts exactly first).
    FloatArith,
    /// C.4 Int/Int `/`: exact or channel O (`oDiv2p53`); a zero divisor raises (E).
    IntTrueDiv,
    /// C.5 float `/`; a zero divisor raises (E).
    FloatTrueDiv,
    /// C.6 CPython `float_floor_div`; a zero divisor raises (E).
    FloatFloorDiv,
    /// C.7 CPython `float_rem`; a zero divisor raises (E).
    FloatMod,
    /// C.23 / C.19 / C.11: the D5p special-value guard sequence for the `**` operator (and the
    /// builtin `pow`, D10), around the CURRENT value source (the host `pow`; #534 C4 / A-M3c
    /// replaces it with `crm_pow`).
    FloatPow,
    /// C.12: i32 `& | ^` of two bools.
    BoolBits,
    /// A compare in i64 (Bool / Int operands, exact).
    CmpInt,
    /// A compare in f64 (Float operands; a Bool converts exactly).
    CmpFloat,
    /// C.1: the exact Int/Float compare (CPython `float_richcompare`).
    CmpMixed,
    /// `and` / `or` of equal reprs: the deciding operand passes through (B.3).
    Logic,
    /// `and` / `or` of distinct reprs: `Mixed`, admitted only as a truth test (D1).
    LogicTruth,
    /// `-x` of an Int (checked: `-i64::MIN` is channel O).
    NegInt,
    /// `-x` of a Float.
    NegFloat,
    /// `+x` of an Int / Float, `int(Int)`, `float(Float)`: the operand unchanged.
    Identity,
    /// `~x` of an Int.
    InvertInt,
    /// C.12: `-b` / `+b` / `~b` of a Bool are Ints.
    BoolUnary,
    /// `not x`: the truthiness authority.
    Not,
    /// `int(Bool)`: the 0/1 int.
    IntOfBool,
    /// C.8: `int(Float)` — NaN → ValueError, ±inf → OverflowError (E), finite past i64 → O.
    IntOfFloat,
    /// `float(Int)` (round-half-even, exact for every i64 the conversion meets).
    FloatOfInt,
    /// `float(Bool)`.
    FloatOfBool,
    /// `abs(Int)` (checked: `abs(i64::MIN)` is channel O).
    AbsInt,
    /// `abs(Float)`.
    AbsFloat,
    /// C.13: `abs(Bool)` is the int 0/1.
    AbsBool,
    /// A `range(...)` `for` iterable (Int / Bool bounds; never a value).
    ForRange,
    /// C.10: a `math.*` call with its D5b guard, around the CURRENT value source (the host
    /// import; #534 C4 / A-M3c replaces the transcendental values with the CR routines).
    MathHost,
    /// C.9: `math.floor` / `math.ceil` → Int (Int identity, Bool zero-extend, Float host value
    /// then the `int(float)` cell).
    MathFloorCeil,
    /// C.23 with `math.pow`'s error classes (step 5: `ValueError`, overflow `OverflowError`).
    MathPow,
}

impl Lowering {
    pub fn name(self) -> &'static str {
        match self {
            Lowering::IntChecked => "i64-checked",
            Lowering::IntBits => "i64-bits",
            Lowering::IntShift => "i64-shift-checked",
            Lowering::IntFloorDiv => "i64-floordiv",
            Lowering::IntMod => "i64-mod",
            Lowering::IntPow => "i64-pow-checked",
            Lowering::FloatArith => "f64-ieee",
            Lowering::IntTrueDiv => "int-truediv-exact-or-O",
            Lowering::FloatTrueDiv => "f64-div",
            Lowering::FloatFloorDiv => "cpython-float_floor_div",
            Lowering::FloatMod => "cpython-float_rem",
            Lowering::FloatPow => "d5p-guards+host-pow",
            Lowering::BoolBits => "i32-bits",
            Lowering::CmpInt => "i64-compare",
            Lowering::CmpFloat => "f64-compare",
            Lowering::CmpMixed => "exact-int-float-compare",
            Lowering::Logic => "short-circuit-value",
            Lowering::LogicTruth => "short-circuit-truth-only",
            Lowering::NegInt => "i64-neg-checked",
            Lowering::NegFloat => "f64-neg",
            Lowering::Identity => "identity",
            Lowering::InvertInt => "i64-invert",
            Lowering::BoolUnary => "bool-to-int-unary",
            Lowering::Not => "truthiness-not",
            Lowering::IntOfBool => "i32-extend",
            Lowering::IntOfFloat => "int-of-float-guarded",
            Lowering::FloatOfInt => "f64-convert-i64",
            Lowering::FloatOfBool => "f64-convert-i32",
            Lowering::AbsInt => "i64-abs-checked",
            Lowering::AbsFloat => "f64-abs",
            Lowering::AbsBool => "i32-extend",
            Lowering::ForRange => "for-range",
            Lowering::MathHost => "d5b-guards+host-math",
            Lowering::MathFloorCeil => "floor-ceil-to-int",
            Lowering::MathPow => "d5p-guards+host-pow(math)",
        }
    }
}

/// A cell's result: a scalar repr, `Mixed` (a value admitted only as a truth test), or no value
/// (a `for` iterable).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Res {
    Sc(Sc),
    Mixed,
    Iter,
}

impl Res {
    pub fn name(self) -> &'static str {
        match self {
            Res::Sc(s) => s.name(),
            Res::Mixed => "Mixed",
            Res::Iter => "Iter",
        }
    }
}

/// An exact cell.
#[derive(Clone, Debug, PartialEq)]
pub struct Cell {
    /// The stable cell id: `<op>(<repr>,…)`.
    pub id: String,
    /// The requirements arm this cell implements (`C.4`, `C.23`, …).
    pub arm: &'static str,
    pub op: &'static str,
    pub operands: Vec<Sc>,
    pub result: Res,
    pub lowering: Lowering,
    /// The repr every operand is converted to (exactly) before the lowering runs; `None` when
    /// the lowering consumes the operands as they are.
    pub operand_repr: Option<Sc>,
    /// The guards, in emission order (documentation + the trace; the lowering implements them).
    pub guards: Vec<&'static str>,
    /// The channel-E exception classes the guards may raise.
    pub raises: Vec<&'static str>,
    /// The loud kinds the guards may produce (a declaration PERMITS a kind; the predicate must
    /// also hold on the evaluation for a licence).
    pub loud: Vec<LoudKind>,
}

impl Cell {
    /// The channels this cell may use (E for every raise, plus each loud kind's channel).
    pub fn channels(&self) -> Vec<Channel> {
        let mut out: Vec<Channel> = Vec::new();
        if !self.raises.is_empty() {
            out.push(Channel::E);
        }
        for k in &self.loud {
            let c = k.channel();
            if !out.contains(&c) {
                out.push(c);
            }
        }
        out
    }

    /// The cell raises through channel E (a `may_raise` cell, D5c).
    pub fn may_raise(&self) -> bool {
        !self.raises.is_empty()
    }

    /// The cell may trap (the NEW-C set: `may_trap`, the restated #496 rule).
    pub fn may_trap(&self) -> bool {
        self.loud.contains(&LoudKind::TNewC)
    }
}

/// One table entry: a cell, or an explicit refusal (with its reason).
#[derive(Clone, Debug, PartialEq)]
pub enum Entry {
    Cell(Cell),
    Refuse {
        id: String,
        arm: &'static str,
        op: &'static str,
        operands: Vec<Sc>,
        reason: String,
    },
}

impl Entry {
    pub fn id(&self) -> &str {
        match self {
            Entry::Cell(c) => &c.id,
            Entry::Refuse { id, .. } => id,
        }
    }
    pub fn cell(&self) -> Option<&Cell> {
        match self {
            Entry::Cell(c) => Some(c),
            Entry::Refuse { .. } => None,
        }
    }
    pub fn op(&self) -> &'static str {
        match self {
            Entry::Cell(c) => c.op,
            Entry::Refuse { op, .. } => op,
        }
    }
    pub fn operands(&self) -> &[Sc] {
        match self {
            Entry::Cell(c) => &c.operands,
            Entry::Refuse { operands, .. } => operands,
        }
    }
}

/// The stable cell id of `op` over `operands`.
pub fn cell_id(op: &str, operands: &[Sc]) -> String {
    let args: Vec<&str> = operands.iter().map(|s| s.name()).collect();
    format!("{op}({})", args.join(","))
}

/// The binary operators (the table's op tokens; `pow` is also the builtin `pow`, D10).
pub const BINARY_OPS: &[&str] = &[
    "add", "sub", "mul", "truediv", "floordiv", "mod", "pow", "lshift", "rshift", "and", "or",
    "xor", "matmul", "eq", "ne", "lt", "le", "gt", "ge", "land", "lor",
];
/// The unary operators.
pub const UNARY_OPS: &[&str] = &["neg", "pos", "invert", "not"];
/// The builtins (name, arities). `pow` (arity 2) shares the binary `pow` cells (D10). `min` …
/// `divmod` are the C.16 builtins: emitter arms exist, admission refuses them (Refuse cells).
pub const BUILTINS: &[(&str, &[usize])] = &[
    ("int", &[1]),
    ("float", &[1]),
    ("abs", &[1]),
    ("len", &[1]),
    ("range", &[1, 2, 3]),
    ("min", &[2]),
    ("max", &[2]),
    ("round", &[1, 2]),
    ("sum", &[1]),
    ("sorted", &[1]),
    ("bool", &[1]),
    ("divmod", &[2]),
];
/// The C.16 builtins (refused at admission; their emitter arms are unreachable).
pub const C16_REFUSED: &[&str] = &["min", "max", "round", "sum", "sorted", "bool", "divmod"];

/// The binary op token of a Python operator.
pub fn binop_token(op: pyths_syntax::operators::BinOp) -> Option<&'static str> {
    use pyths_syntax::operators::BinOp as B;
    Some(match op {
        B::Add => "add",
        B::Sub => "sub",
        B::Mul => "mul",
        B::Div => "truediv",
        B::FloorDiv => "floordiv",
        B::Mod => "mod",
        B::Pow => "pow",
        B::ShiftLeft => "lshift",
        B::ShiftRight => "rshift",
        B::BitAnd => "and",
        B::BitOr => "or",
        B::BitXor => "xor",
        B::MatMul => "matmul",
        B::Eq => "eq",
        B::NotEq => "ne",
        B::Lt => "lt",
        B::LtEq => "le",
        B::Gt => "gt",
        B::GtEq => "ge",
        B::And => "land",
        B::Or => "lor",
        B::In | B::NotIn | B::Is | B::IsNot | B::NullishCoalesce | B::Pipeline => return None,
    })
}

/// The unary op token of a Python operator.
pub fn unop_token(op: pyths_syntax::operators::UnaryOp) -> &'static str {
    use pyths_syntax::operators::UnaryOp as U;
    match op {
        U::Neg => "neg",
        U::Pos => "pos",
        U::BitNot => "invert",
        U::Not => "not",
    }
}

/// The math token of a `MATH_FUNCTIONS` name (`math.<f>`), for both spellings.
pub fn math_token(f: &str) -> Option<&'static str> {
    crate::emit::MATH_FUNCTIONS
        .iter()
        .find(|(n, _)| *n == f)
        .map(|(n, _)| match *n {
            "sqrt" => "math.sqrt",
            "sin" => "math.sin",
            "cos" => "math.cos",
            "tan" => "math.tan",
            "asin" => "math.asin",
            "acos" => "math.acos",
            "atan" => "math.atan",
            "log" => "math.log",
            "log2" => "math.log2",
            "log10" => "math.log10",
            "exp" => "math.exp",
            "ceil" => "math.ceil",
            "floor" => "math.floor",
            "fabs" => "math.fabs",
            "atan2" => "math.atan2",
            "pow" => "math.pow",
            other => unreachable!("MATH_FUNCTIONS entry {other} has no table token"),
        })
}

/// The D5b guard table of a transcendental / native `math.*` (requirements §3 D5b): (guards,
/// channel-E classes).
fn d5b(f: &str) -> (Vec<&'static str>, Vec<&'static str>) {
    match f {
        "math.sqrt" => (vec!["x < 0 -> ValueError"], vec!["ValueError"]),
        "math.log" | "math.log2" | "math.log10" => {
            (vec!["x <= 0 -> ValueError"], vec!["ValueError"])
        }
        "math.exp" => (
            vec!["finite x with an infinite result -> OverflowError"],
            vec!["OverflowError"],
        ),
        "math.sin" | "math.cos" | "math.tan" => {
            (vec!["x == +-inf -> ValueError"], vec!["ValueError"])
        }
        "math.asin" | "math.acos" => (vec!["|x| > 1 -> ValueError"], vec!["ValueError"]),
        // atan, atan2, fabs: never raise (NaN propagates).
        _ => (vec![], vec![]),
    }
}

const D5P_STEPS: &[&str] = &[
    "1: y == +-0.0 -> 1.0",
    "2: x nan -> nan; y nan -> (x == 1.0 ? 1.0 : nan)",
    "3: y == +-inf -> |x| == 1.0 ? 1.0 : ((y > 0) == (|x| > 1.0) ? inf : 0.0)",
    "4: x == +-inf -> +-inf / +-0.0 by the sign of y and odd-integer y",
    "5a: x == 0 and y < 0 -> ZeroDivisionError (**) | ValueError (math.pow)",
    "5b: x < 0 and y non-integral -> (**) pow(-x, y) == inf ? OverflowError : R complex-result | (math.pow) ValueError",
    "5c: finite value (host pow); an infinite result -> OverflowError",
];

fn refuse(arm: &'static str, op: &'static str, operands: &[Sc], why: &str) -> Entry {
    let id = cell_id(op, operands);
    Entry::Refuse {
        reason: format!(
            "[A3 {arm} {id}] {why} is not supported on the WASM fast path; function stays on the \
             CPython/JS path"
        ),
        id,
        arm,
        op,
        operands: operands.to_vec(),
    }
}

#[allow(clippy::too_many_arguments)]
fn cell(
    arm: &'static str,
    op: &'static str,
    operands: &[Sc],
    result: Res,
    lowering: Lowering,
    operand_repr: Option<Sc>,
    guards: Vec<&'static str>,
    raises: Vec<&'static str>,
    loud: Vec<LoudKind>,
) -> Entry {
    Entry::Cell(Cell {
        id: cell_id(op, operands),
        arm,
        op,
        operands: operands.to_vec(),
        result,
        lowering,
        operand_repr,
        guards,
        raises,
        loud,
    })
}

/// Classify ONE (op, operand tuple). Total: every key of the alphabet answers.
fn classify(op: &'static str, o: &[Sc]) -> Entry {
    use LoudKind::*;
    use Lowering::*;
    use Sc::*;
    let any_float = o.contains(&Float);
    let all_bool = o.iter().all(|s| *s == Bool);
    let r = |s: Sc| Res::Sc(s);
    match (op, o) {
        ("add" | "sub" | "mul", [_, _]) if any_float => cell(
            "A3", op, o, r(Float), FloatArith, Some(Float), vec![], vec![], vec![],
        ),
        ("add" | "sub" | "mul", [_, _]) => cell(
            "C.15",
            op,
            o,
            r(Int),
            IntChecked,
            Some(Int),
            vec!["i64 overflow -> __ovf"],
            vec![],
            vec![OI64],
        ),
        ("truediv", [_, _]) if any_float => cell(
            "C.5",
            op,
            o,
            r(Float),
            FloatTrueDiv,
            Some(Float),
            vec!["zero divisor (incl. -0.0) -> ZeroDivisionError"],
            vec!["ZeroDivisionError"],
            vec![],
        ),
        ("truediv", [_, _]) => cell(
            "C.4",
            op,
            o,
            r(Float),
            IntTrueDiv,
            Some(Int),
            vec![
                "zero divisor -> ZeroDivisionError",
                "an operand not an exact double (|x| > 2^53) -> __ovf (OVF_INT_TRUEDIV)",
            ],
            vec!["ZeroDivisionError"],
            vec![ODiv2p53],
        ),
        ("floordiv", [_, _]) if any_float => cell(
            "C.6",
            op,
            o,
            r(Float),
            FloatFloorDiv,
            Some(Float),
            vec!["zero divisor -> ZeroDivisionError"],
            vec!["ZeroDivisionError"],
            vec![],
        ),
        ("floordiv", [_, _]) => cell(
            "C.15",
            op,
            o,
            r(Int),
            IntFloorDiv,
            Some(Int),
            vec!["zero divisor -> trap (NEW-C)", "i64::MIN // -1 -> __ovf"],
            vec![],
            vec![OI64, TNewC],
        ),
        ("mod", [_, _]) if any_float => cell(
            "C.7",
            op,
            o,
            r(Float),
            FloatMod,
            Some(Float),
            vec!["zero divisor -> ZeroDivisionError"],
            vec!["ZeroDivisionError"],
            vec![],
        ),
        ("mod", [_, _]) => cell(
            "C.15",
            op,
            o,
            r(Int),
            IntMod,
            Some(Int),
            vec!["zero divisor -> trap (NEW-C)"],
            vec![],
            vec![TNewC],
        ),
        ("pow", [_, _]) if any_float => cell(
            "C.23",
            op,
            o,
            r(Float),
            FloatPow,
            Some(Float),
            D5P_STEPS.to_vec(),
            vec!["ZeroDivisionError", "OverflowError"],
            vec![ComplexResult],
        ),
        ("pow", [_, _]) => cell(
            "C.11",
            op,
            o,
            r(Int),
            IntPow,
            Some(Int),
            vec![
                "0 ** negative -> ZeroDivisionError",
                "negative exponent -> __ovf (CPython returns a float)",
                "i64 overflow -> __ovf",
            ],
            vec!["ZeroDivisionError"],
            vec![OI64, OIntNegPow],
        ),
        ("lshift" | "rshift", [_, _]) if any_float => refuse(
            "C.17",
            op,
            o,
            "a shift of a float (CPython: TypeError)",
        ),
        ("lshift", [_, _]) => cell(
            "C.15",
            op,
            o,
            r(Int),
            IntShift,
            Some(Int),
            vec!["negative count -> ValueError", "i64 overflow -> __ovf"],
            vec!["ValueError"],
            vec![OI64],
        ),
        ("rshift", [_, _]) => cell(
            "C.15",
            op,
            o,
            r(Int),
            IntShift,
            Some(Int),
            vec!["negative count -> ValueError"],
            vec!["ValueError"],
            vec![],
        ),
        ("and" | "or" | "xor", [_, _]) if any_float => refuse(
            "C.17",
            op,
            o,
            "a bitwise operator on a float (CPython: TypeError)",
        ),
        ("and" | "or" | "xor", [_, _]) if all_bool => cell(
            "C.12", op, o, r(Bool), BoolBits, None, vec![], vec![], vec![],
        ),
        ("and" | "or" | "xor", [_, _]) => cell(
            "C.12", op, o, r(Int), IntBits, Some(Int), vec![], vec![], vec![],
        ),
        ("matmul", [_, _]) => refuse("C.17", op, o, "`@` of numbers (CPython: TypeError)"),
        ("eq" | "ne" | "lt" | "le" | "gt" | "ge", [Int, Float] | [Float, Int]) => cell(
            "C.1", op, o, r(Bool), CmpMixed, None, vec![], vec![], vec![],
        ),
        ("eq" | "ne" | "lt" | "le" | "gt" | "ge", [_, _]) if any_float => cell(
            "C.1", op, o, r(Bool), CmpFloat, Some(Float), vec![], vec![], vec![],
        ),
        ("eq" | "ne" | "lt" | "le" | "gt" | "ge", [_, _]) => cell(
            "C.1", op, o, r(Bool), CmpInt, Some(Int), vec![], vec![], vec![],
        ),
        ("land" | "lor", [a, b]) if a == b => {
            cell("B.3", op, o, r(*a), Logic, None, vec![], vec![], vec![])
        }
        ("land" | "lor", [_, _]) => cell(
            "B.3",
            op,
            o,
            Res::Mixed,
            LogicTruth,
            None,
            vec!["value position -> mixed-type refusal"],
            vec![],
            vec![],
        ),
        ("neg" | "pos" | "invert", [Bool]) => cell(
            "C.12", op, o, r(Int), BoolUnary, None, vec![], vec![], vec![],
        ),
        ("neg", [Int]) => cell(
            "C.15",
            op,
            o,
            r(Int),
            NegInt,
            None,
            vec!["-i64::MIN -> __ovf"],
            vec![],
            vec![OI64],
        ),
        ("neg", [Float]) => cell("A3", op, o, r(Float), NegFloat, None, vec![], vec![], vec![]),
        ("pos", [s]) => cell("A3", op, o, r(*s), Identity, None, vec![], vec![], vec![]),
        ("invert", [Int]) => cell("A3", op, o, r(Int), InvertInt, None, vec![], vec![], vec![]),
        ("invert", [Float]) => refuse("C.17", op, o, "`~` of a float (CPython: TypeError)"),
        ("not", [_]) => cell("A3", op, o, r(Bool), Not, None, vec![], vec![], vec![]),
        ("int", [Int]) => cell("C.8", op, o, r(Int), Identity, None, vec![], vec![], vec![]),
        ("int", [Bool]) => cell("C.8", op, o, r(Int), IntOfBool, None, vec![], vec![], vec![]),
        ("int", [Float]) => cell(
            "C.8",
            op,
            o,
            r(Int),
            IntOfFloat,
            None,
            vec![
                "nan -> ValueError",
                "+-inf -> OverflowError",
                "finite outside i64 -> __ovf",
            ],
            vec!["ValueError", "OverflowError"],
            vec![OI64],
        ),
        ("float", [Float]) => cell("C.9b", op, o, r(Float), Identity, None, vec![], vec![], vec![]),
        ("float", [Int]) => cell("C.9b", op, o, r(Float), FloatOfInt, None, vec![], vec![], vec![]),
        ("float", [Bool]) => {
            cell("C.9b", op, o, r(Float), FloatOfBool, None, vec![], vec![], vec![])
        }
        ("abs", [Int]) => cell(
            "C.15",
            op,
            o,
            r(Int),
            AbsInt,
            None,
            vec!["abs(i64::MIN) -> __ovf"],
            vec![],
            vec![OI64],
        ),
        ("abs", [Float]) => cell("C.13", op, o, r(Float), AbsFloat, None, vec![], vec![], vec![]),
        ("abs", [Bool]) => cell("C.13", op, o, r(Int), AbsBool, None, vec![], vec![], vec![]),
        ("len", [_]) => refuse("C.16", op, o, "`len` of a number (CPython: TypeError)"),
        ("range", _) if any_float => refuse(
            "C.14",
            op,
            o,
            "`range` with a float argument (CPython: TypeError)",
        ),
        ("range", _) => cell(
            "C.14",
            op,
            o,
            Res::Iter,
            ForRange,
            Some(Int),
            vec!["step 0 -> ValueError"],
            vec!["ValueError"],
            vec![],
        ),
        (b, _) if C16_REFUSED.contains(&b) => refuse(
            "C.16",
            op,
            o,
            "a builtin with no admitted WASM cell (`min`/`max`/`round`/`sum`/`sorted`/`bool`/`divmod`)",
        ),
        ("math.floor" | "math.ceil", [s]) => cell(
            "C.9",
            op,
            o,
            r(Int),
            MathFloorCeil,
            None,
            if *s == Float {
                vec![
                    "nan -> ValueError",
                    "+-inf -> OverflowError",
                    "finite outside i64 -> __ovf",
                ]
            } else {
                vec![]
            },
            if *s == Float {
                vec!["ValueError", "OverflowError"]
            } else {
                vec![]
            },
            if *s == Float { vec![OI64] } else { vec![] },
        ),
        ("math.pow", [_, _]) => cell(
            "C.23",
            op,
            o,
            r(Float),
            MathPow,
            Some(Float),
            D5P_STEPS.to_vec(),
            vec!["ValueError", "OverflowError"],
            vec![],
        ),
        (m, _) if m.starts_with("math.") => {
            let (guards, raises) = d5b(m);
            cell(
                "C.10",
                op,
                o,
                r(Float),
                MathHost,
                Some(Float),
                guards,
                raises,
                vec![],
            )
        }
        _ => refuse("C.16", op, o, "an operation with no table cell"),
    }
}

fn tuples(n: usize) -> Vec<Vec<Sc>> {
    let mut out: Vec<Vec<Sc>> = vec![vec![]];
    for _ in 0..n {
        out = out
            .into_iter()
            .flat_map(|t| {
                Sc::ALL.iter().map(move |s| {
                    let mut t = t.clone();
                    t.push(*s);
                    t
                })
            })
            .collect();
    }
    out
}

/// Every key of the admitted scalar alphabet: (op, arity).
pub fn alphabet() -> Vec<(&'static str, usize)> {
    let mut keys: Vec<(&'static str, usize)> = Vec::new();
    for op in BINARY_OPS {
        keys.push((op, 2));
    }
    for op in UNARY_OPS {
        keys.push((op, 1));
    }
    for (b, arities) in BUILTINS {
        for a in arities.iter() {
            keys.push((b, *a));
        }
    }
    for (f, arity) in crate::emit::MATH_FUNCTIONS {
        keys.push((
            math_token(f).expect("every MATH_FUNCTIONS entry has a token"),
            *arity as usize,
        ));
    }
    keys
}

struct Table {
    rows: Vec<Entry>,
    index: HashMap<String, usize>,
}

fn build() -> Table {
    let mut rows = Vec::new();
    for (op, arity) in alphabet() {
        for t in tuples(arity) {
            rows.push(classify(op, &t));
        }
    }
    let mut index = HashMap::new();
    for (i, e) in rows.iter().enumerate() {
        let prev = index.insert(e.id().to_string(), i);
        assert!(prev.is_none(), "duplicate cell id {}", e.id());
    }
    Table { rows, index }
}

fn table() -> &'static Table {
    static T: OnceLock<Table> = OnceLock::new();
    T.get_or_init(build)
}

/// Every entry, in the table's canonical order.
pub fn entries() -> &'static [Entry] {
    &table().rows
}

/// NC35 (validation V2.5): the expected-cell pin's paired control — a table override that flips
/// `pow(Int,Float)` and `truediv(Bool,Int)` to Refuse. `cfg(test)`: thread-local; a `test-faults`
/// build: the codegen fault `nc35_table_override`. A shipped binary has neither.
pub const NC35_FLIPPED: &[&str] = &["pow(Int,Float)", "truediv(Bool,Int)"];
#[cfg(test)]
thread_local! {
    pub(crate) static NC35_OVERRIDE: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}
#[cfg(test)]
fn nc35_override() -> bool {
    NC35_OVERRIDE.with(|c| c.get())
}
#[cfg(all(not(test), feature = "test-faults"))]
fn nc35_override() -> bool {
    crate::test_faults::active().as_deref() == Some("nc35_table_override")
}
#[cfg(all(not(test), not(feature = "test-faults")))]
#[inline]
fn nc35_override() -> bool {
    false
}

fn nc35_refused() -> &'static [Entry] {
    static R: OnceLock<Vec<Entry>> = OnceLock::new();
    R.get_or_init(|| {
        NC35_FLIPPED
            .iter()
            .map(|id| {
                let e = by_id_raw(id).expect("NC35 flips a real cell");
                refuse(
                    "NC35",
                    e.op(),
                    e.operands(),
                    "the NC35 table-override mutant",
                )
            })
            .collect()
    })
}

fn by_id_raw(id: &str) -> Option<&'static Entry> {
    let t = table();
    t.index.get(id).map(|i| &t.rows[*i])
}

/// Apply the active override to one entry (identity when no mutant is on).
fn overridden(e: &'static Entry) -> &'static Entry {
    if nc35_override() {
        if let Some(i) = NC35_FLIPPED.iter().position(|id| *id == e.id()) {
            return &nc35_refused()[i];
        }
    }
    e
}

/// THE lookup: the entry of `op` over `operands` (`None` only for a key outside the alphabet —
/// a wrong arity or an unknown op).
pub fn entry(op: &str, operands: &[Sc]) -> Option<&'static Entry> {
    by_id_raw(&cell_id(op, operands)).map(overridden)
}

/// Every entry as the emitter sees it (the active override applied): what the dumps print.
pub fn live_entries() -> Vec<&'static Entry> {
    entries().iter().map(overridden).collect()
}

/// The exact cell of `op` over `operands`, or `None` (a Refuse entry or a key outside the table).
pub fn lookup(op: &str, operands: &[Sc]) -> Option<&'static Cell> {
    entry(op, operands).and_then(Entry::cell)
}

/// The entry by its stable id.
pub fn by_id(id: &str) -> Option<&'static Entry> {
    by_id_raw(id).map(overridden)
}

/// C.16 / NC8: the admission ↔ table agreement. Every builtin / math name the admission
/// authority admits (`admitted_builtins`, `admitted_math`) must have an exact cell at EVERY
/// operand tuple of its admitted arity (a Float `range` bound is the one admitted-but-Refuse row:
/// the typed check refuses it, C.14), and every C.16 builtin must be Refuse throughout. Returns
/// the problems (empty = agreement).
pub fn completeness_problems(
    admitted_builtins: &[(&str, (usize, usize))],
    admitted_math: &[(&str, usize)],
) -> Vec<String> {
    let mut out = Vec::new();
    for (name, (lo, hi)) in admitted_builtins {
        for arity in *lo..=*hi {
            for t in tuples(arity) {
                let op: &str = if *name == "pow" { "pow" } else { name };
                match entry(op, &t) {
                    None => out.push(format!(
                        "admitted builtin `{name}` at arity {arity} has no table entry ({})",
                        cell_id(op, &t)
                    )),
                    // `range` is admitted only as a `for` iterable (a Float bound is C.14's typed
                    // refusal); `len` only of a CONTAINER (its scalar rows are C.16 Refuse: the
                    // container arms are outside the scalar table).
                    Some(Entry::Refuse { arm, .. })
                        if (*name != "range" || *arm != "C.14")
                            && (*name != "len" || *arm != "C.16") =>
                    {
                        out.push(format!(
                            "admitted builtin `{name}` has no exact cell at {} (Refuse)",
                            cell_id(op, &t)
                        ))
                    }
                    _ => {}
                }
            }
        }
    }
    for (name, arity) in admitted_math {
        let Some(tok) = math_token(name) else {
            out.push(format!("admitted math name `{name}` has no table token"));
            continue;
        };
        for t in tuples(*arity) {
            if lookup(tok, &t).is_none() {
                out.push(format!(
                    "admitted math `{name}` has no exact cell at {}",
                    cell_id(tok, &t)
                ));
            }
        }
    }
    for b in C16_REFUSED {
        if admitted_builtins.iter().any(|(n, _)| n == b) {
            out.push(format!(
                "builtin `{b}` is admitted, but the table refuses it (no exact cell)"
            ));
        }
    }
    out
}

// ------------------------------------------------------------------------------------------------
// Machine-readable dumps (the hidden `pyths numrepr-table` subcommand; G-A2's interface)
// ------------------------------------------------------------------------------------------------

fn esc(s: &str) -> String {
    s.replace('\\', "\\\\").replace('"', "\\\"")
}

fn jlist(xs: &[&str]) -> String {
    let parts: Vec<String> = xs.iter().map(|x| format!("\"{}\"", esc(x))).collect();
    format!("[{}]", parts.join(","))
}

/// THE table as JSON lines (one object per entry, the canonical order): `id`, `arm`, `op`,
/// `operands`, `kind` (`cell` | `refuse`), and for a cell `result`, `lowering`, `operand_repr`,
/// `guards`, `raises`, `channels`, `loud`; for a refusal `reason`. Stable: the G-A2 drift test of
/// the data-engine spine and the PBT ledger read it.
pub fn table_json() -> String {
    let mut lines = Vec::new();
    for e in live_entries() {
        let operands: Vec<&str> = e.operands().iter().map(|s| s.name()).collect();
        let line = match e {
            Entry::Cell(c) => {
                let channels: Vec<&str> = c.channels().iter().map(|c| c.name()).collect();
                let loud: Vec<&str> = c.loud.iter().map(|k| k.name()).collect();
                format!(
                    "{{\"id\":\"{}\",\"arm\":\"{}\",\"op\":\"{}\",\"operands\":{},\"kind\":\"cell\",\"result\":\"{}\",\"lowering\":\"{}\",\"operand_repr\":{},\"guards\":{},\"raises\":{},\"channels\":{},\"loud\":{}}}",
                    esc(&c.id),
                    c.arm,
                    c.op,
                    jlist(&operands),
                    c.result.name(),
                    c.lowering.name(),
                    c.operand_repr.map_or("null".to_string(), |s| format!("\"{}\"", s.name())),
                    jlist(&c.guards),
                    jlist(&c.raises),
                    jlist(&channels),
                    jlist(&loud),
                )
            }
            Entry::Refuse {
                id, arm, op, reason, ..
            } => format!(
                "{{\"id\":\"{}\",\"arm\":\"{}\",\"op\":\"{}\",\"operands\":{},\"kind\":\"refuse\",\"reason\":\"{}\"}}",
                esc(id),
                arm,
                op,
                jlist(&operands),
                esc(reason)
            ),
        };
        lines.push(line);
    }
    lines.join("\n")
}

/// The human/diff-readable table (`verification/numrepr-table.txt`): one tab-separated line per
/// entry — `id  kind  result  lowering  loud-kinds  raises` — after a pinned header.
pub fn table_text() -> String {
    let mut out = String::from(
        "# #493a A3 scalar numeric-repr table (GENERATED by `pyths numrepr-table --format text`; do not edit)\n# id\tkind\tresult\tlowering\tloud\traises\n",
    );
    for e in live_entries() {
        match e {
            Entry::Cell(c) => {
                let loud: Vec<&str> = c.loud.iter().map(|k| k.name()).collect();
                out.push_str(&format!(
                    "{}\tcell\t{}\t{}\t{}\t{}\n",
                    c.id,
                    c.result.name(),
                    c.lowering.name(),
                    if loud.is_empty() {
                        "-".to_string()
                    } else {
                        loud.join(",")
                    },
                    if c.raises.is_empty() {
                        "-".to_string()
                    } else {
                        c.raises.join(",")
                    },
                ));
            }
            Entry::Refuse { id, arm, .. } => {
                out.push_str(&format!("{id}\trefuse\t-\t{arm}\t-\t-\n"));
            }
        }
    }
    out
}

/// `tests/pythscribe/loud_rows.json`: cell id → the declared loud kinds, for every exact cell
/// that declares at least one (generated from the table's loud-kinds column, plan 4.1b).
pub fn loud_rows_json() -> String {
    let mut rows: Vec<String> = Vec::new();
    for c in live_entries().into_iter().filter_map(Entry::cell) {
        if c.loud.is_empty() {
            continue;
        }
        let loud: Vec<&str> = c.loud.iter().map(|k| k.name()).collect();
        rows.push(format!("    \"{}\": {}", esc(&c.id), jlist(&loud)));
    }
    let kinds: Vec<String> = LoudKind::ALL
        .iter()
        .map(|k| format!("    \"{}\": \"{}\"", k.name(), k.channel().name()))
        .collect();
    format!(
        "{{\n  \"_generated_by\": \"pyths numrepr-table --format loud-rows\",\n  \"kinds\": {{\n{}\n  }},\n  \"rows\": {{\n{}\n  }}\n}}\n",
        kinds.join(",\n"),
        rows.join(",\n")
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The ops the loud predicates key on, plus neighbours that must answer `false`.
    const LICENCE_OPS: [&str; 10] = [
        "truediv",
        "pow",
        "floordiv",
        "mod",
        "subscript",
        "subscript_store",
        "add",
        "neg",
        "int",
        "mul",
    ];

    /// Every (op, args, outcome) shape over a small pool, with one hole `H` substituted by `big`
    /// (in an arg slot, or as the outcome's int).
    #[allow(clippy::type_complexity)] // C0 lint: a test-only predicate signature, spelled once
    fn licence_rows(
        pred: &dyn Fn(&str, &[PyVal], &PyOutcome) -> Vec<&'static str>,
        big: PyVal,
    ) -> Vec<String> {
        use PyOutcome::*;
        use PyVal::*;
        let pool = [
            Int(0),
            Int(3),
            Int(-7),
            Int((1 << 53) + 1),
            Bool(true),
            Float(1.5),
        ];
        let outcomes = |h: &PyVal| {
            vec![
                Value(h.clone()),
                Value(Int(5)),
                Value(Float(0.5)),
                Value(Complex),
                Raised("IndexError".into()),
                Raised("ZeroDivisionError".into()),
            ]
        };
        let mut out = Vec::new();
        for op in LICENCE_OPS {
            for slot in 0..3usize {
                for a in &pool {
                    for b in &pool {
                        let mut args = vec![a.clone(), b.clone()];
                        if slot < 2 {
                            args[slot] = big.clone();
                        }
                        // the label names the hole `H`, never the substituted value: only ANSWERS compare
                        for (oi, o) in outcomes(&big).iter().enumerate() {
                            out.push(format!(
                                "{op} slot{slot} {a:?},{b:?} outcome#{oi} -> {:?}",
                                pred(op, &args, o)
                            ));
                        }
                    }
                }
            }
        }
        out
    }

    /// Review m3b r2 S-r2-2: the licence for `int_of`'s saturation of an int past i128 (`BigInt(sign)`)
    /// is that every predicate compares an int only with 0, +-2^53 and the i64 bounds, so its answer is
    /// CONSTANT on every int of one sign with |x| >= 2^64. Pinned: per sign, the answers on
    /// `BigInt(sign)` equal those on 2^64, 2^100 and i128::MAX (in every arg slot and as the outcome),
    /// for every kind x op. A future predicate doing arithmetic / parity / `a == b` on `int_of` breaks it.
    #[test]
    fn bigint_saturation_licence_every_kind_is_constant_past_2_64() {
        let real = |op: &str, a: &[PyVal], o: &PyOutcome| holding_kinds(op, a, o);
        for sign in [1i128, -1] {
            let want = licence_rows(&real, PyVal::BigInt(sign as i8));
            for m in [1i128 << 64, 1i128 << 100, i128::MAX] {
                assert_eq!(
                    licence_rows(&real, PyVal::Int(sign * m)),
                    want,
                    "sign {sign}, |x| = {m}"
                );
            }
        }
        // paired control: a predicate keyed on PARITY (arithmetic on `int_of`) is not constant past 2^64,
        // and the same comparison catches it (2^64 is even, i128::MAX odd)
        let parity = |_: &str, a: &[PyVal], _: &PyOutcome| -> Vec<&'static str> {
            if a.iter().filter_map(int_of).any(|x| x % 2 != 0) {
                vec!["odd"]
            } else {
                vec![]
            }
        };
        assert_ne!(
            licence_rows(&parity, PyVal::Int(1 << 64)),
            licence_rows(&parity, PyVal::Int(i128::MAX)),
            "the licence check must go RED on a predicate that does arithmetic"
        );
    }

    #[test]
    fn table_is_total_over_the_alphabet() {
        let mut n = 0;
        for (op, arity) in alphabet() {
            for t in tuples(arity) {
                assert!(entry(op, &t).is_some(), "{}", cell_id(op, &t));
                n += 1;
            }
        }
        assert_eq!(n, entries().len());
    }

    #[test]
    fn cell_ids_are_stable_strings() {
        assert_eq!(cell_id("add", &[Sc::Int, Sc::Int]), "add(Int,Int)");
        assert_eq!(
            lookup("truediv", &[Sc::Bool, Sc::Int]).unwrap().lowering,
            Lowering::IntTrueDiv
        );
        assert_eq!(
            lookup("pow", &[Sc::Int, Sc::Float]).unwrap().lowering,
            Lowering::FloatPow
        );
        assert!(lookup("invert", &[Sc::Float]).is_none());
        assert!(matches!(
            entry("min", &[Sc::Int, Sc::Int]),
            Some(Entry::Refuse { arm: "C.16", .. })
        ));
    }

    #[test]
    fn loud_kinds_have_one_channel_each_and_are_disjoint_on_witnesses() {
        use PyOutcome::*;
        use PyVal::*;
        let w: &[(&str, Vec<PyVal>, PyOutcome)] = &[
            (
                "add",
                vec![Int(i64::MAX as i128), Int(1)],
                Value(Int(1i128 << 63)),
            ),
            (
                "truediv",
                vec![Int((1 << 53) + 1), Int(3)],
                Value(Float(3002399751580331.0)),
            ),
            (
                "pow",
                vec![Int(3), Int(-6)],
                Value(Float(0.0013717421124828531)),
            ),
            ("pow", vec![Float(-8.0), Float(1.0 / 3.0)], Value(Complex)),
            (
                "floordiv",
                vec![Int(1), Int(0)],
                Raised("ZeroDivisionError".into()),
            ),
        ];
        for (op, args, out) in w {
            let hits: Vec<LoudKind> = LoudKind::ALL
                .iter()
                .copied()
                .filter(|k| loud_pred(*k, op, args, out))
                .collect();
            assert_eq!(hits.len(), 1, "{op} {args:?}: {hits:?}");
        }
        assert!(!loud_pred(
            LoudKind::ODiv2p53,
            "truediv",
            &[Int(3), Int(2)],
            &Value(Float(1.5))
        ));
        assert!(!loud_pred(
            LoudKind::ODiv2p53,
            "add",
            &[Int(1 << 60), Int(1)],
            &Value(Int((1 << 60) + 1))
        ));
    }

    #[test]
    fn dumps_are_well_formed() {
        for l in table_json().lines() {
            serde_json::from_str::<serde_json::Value>(l).expect("table row is JSON");
        }
        serde_json::from_str::<serde_json::Value>(&loud_rows_json()).expect("loud rows JSON");
        assert!(table_text().lines().count() > entries().len());
    }
}
