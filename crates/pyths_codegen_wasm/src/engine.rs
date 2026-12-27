//! Spine M3 (`plans/PLAN_spine_M3.md`; spec `specs/23-09-26-lib-data-engine-spine/` M3.1–M3.3): the
//! ENGINE module — one K1 element kernel behind ONE host-neutral batch entry
//! `__pyths_batch_<fn>(in_ptr: i32, out_ptr: i32) -> i32` over the `pyths-0.2.10-arrow-batch-v1` layout
//! (`abi.rs`).
//!
//! The pieces, each the ONE authority of its question:
//!
//! * [`EngineSpec`] / [`Lane`] — the batch descriptor grammar (§1.3): the column lane `int | float | bool`,
//!   optionally `| None` (an `object` column's `None`) or `| NA` (D-3 b-min `pd.NA`), and plain constants.
//! * [`specialise`] — D-11 + the Optional tagged slot. The kernel's parameters are typed from the
//!   OBSERVATION (the lanes), never the annotation. A slot lane lowers to the scalar value plus a hidden
//!   `int` KIND parameter (0 value, 1 `None`, 2 `pd.NA`); every admitted use of the slot is desugared
//!   into plain scalar code over (value, kind) and the engine helpers ([`helper_source`]), so the SHIPPED
//!   analysis, typed checks, operator table and D2 return-exactness check admit the result exactly as any
//!   scalar kernel (no second lowering: M3 reuses the shipped raise primitive, D-M3-1). Any other use of the
//!   slot is refused `binding-not-modelled` naming it (closed world).
//! * [`engine_ops_refusal`] — the engine operation table's closed world (R-A3-12), run over the
//!   specialised target body BEFORE emission (`engine_ops.rs` holds the table).
//! * [`batch_entry`] — the batch entry: header + descriptor checks (`ST_INTERNAL`), the per-tag loaders
//!   (IC-1), the row cursor, `__ovf` FIRST then `__err_code` per row (R-A2-8), the result writer.
//!
//! Intrinsic stubs: `__pyths_refuse_<T>(r)` (channel R: `global.set __refuse r; unreachable`) and
//! `__pyths_none_ret_<T>()` (marks an Optional return's `None` for the batch entry) are ordinary `def`s in
//! the helper source (so admission and typing treat them as user functions) whose BODY the emitter
//! replaces ([`stub_of`]).

use std::collections::BTreeSet;

use pyths_syntax::ast::{Expr, ExprKind, Module, Param, Stmt, StmtKind};
use pyths_syntax::operators::{BinOp, UnaryOp};
use pyths_syntax::span::Span;
use pyths_syntax::walk;
use pyths_types::types::Type;
use wasm_encoder::{BlockType, Instruction as I, MemArg, ValType};

use crate::abi;

/// A.4 A4-E (E-3 / E-4): the str slot cells of the slot desugarer (R-A2-5a's string cells, decision Q3).
#[path = "engine_str.rs"]
mod str_slots;

/// The export-name prefix of a batch entry (`__pyths_batch_<fn>`).
pub const BATCH_PREFIX: &str = "__pyths_batch_";
/// The engine's EXPORT namespace (`__pyths_batch_<fn>`, `__pyths_abi`) and the parse-time spelling of the engine
/// helpers in [`helper_source`]: a user top-level `def` / `class` or parameter with the prefix is refused (export
/// hygiene). It is NOT the namespace of the identifiers the engine synthesises INTO the specialised kernel: those
/// are [`ENGINE_NS`] names.
pub const RESERVED_PREFIX: &str = "__pyths_";

/// THE namespace of every identifier the engine synthesises into the specialised module (K2NS, codex r2 on A4-R):
/// the K2 field variables (`f<i>`), the hidden kind parameters (`k` / `k<i>`) and the engine helpers
/// (`<helper>_<T>`, `naguard`). `$` is not an identifier character in Python or in PythScribe (the lexer's
/// identifier regex; PEP 3131 `XID_Start XID_Continue*`), so NO user binding of ANY form -- a body assignment, a
/// loop / `with` / `except` / walrus / comprehension target, a nested `def`, a `global`, a parameter -- and no user
/// READ can spell one: a user local never shadows a field or a kind, and an unbound user call never resolves to a
/// helper. Before this authority they were spelled `__pyths_<base>`, and only top-level definitions and parameters
/// were refused, so `def f(row): __pyths_f0 = 100; return row["a"] + __pyths_f0` specialised to
/// `def f(__pyths_f0: int): __pyths_f0 = 100; return __pyths_f0 + __pyths_f0` (200 where CPython gives 107). The
/// specialised module is an AST handed straight to the shipped analysis and emitter (never printed or re-parsed),
/// and names never reach the binary (no `name` section; functions are indexed by statement order, parameters by
/// position), so the emitted bytes of every NON-colliding kernel are unchanged. The same design as the WASM
/// emitter's compiler temporaries (`emit::tmp_name`, A4-R codex r1 B1).
pub const ENGINE_NS: &str = "$pyths_";

/// The three classes of engine-synthesised identifier. Each class has its OWN paired mutant (K2NS codex r1 SF-2:
/// one global mutant would let a class whose witnesses all went RED for another class's reason hide a gap).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NameClass {
    /// The K2 field variables `f<i>` ([`field_var`]).
    Field,
    /// The hidden kind parameters of a slot lane, K1 `k` / K2 `k<i>` ([`kind_param`]).
    Kind,
    /// The engine helpers `<helper>_<T>` and `naguard` ([`engine_helpers`], `Rw::helper`, `Rw::none_return`, the
    /// `naguard` calls, [`stub_of`]).
    Helper,
}

impl NameClass {
    pub const ALL: [NameClass; 3] = [NameClass::Field, NameClass::Kind, NameClass::Helper];

    /// The test-faults compiler fault that spells THIS class back in the user namespace (the shipped-path twin of
    /// the `cfg(test)` [`NAMES_IN_USER_NS`] bit; `tests/pythscribe/data_engine/test_k2ns_names.py`).
    pub const fn fault(self) -> &'static str {
        match self {
            NameClass::Field => "engine_field_names_in_user_ns",
            NameClass::Kind => "engine_kind_names_in_user_ns",
            NameClass::Helper => "engine_helper_names_in_user_ns",
        }
    }

    #[cfg(test)]
    pub(crate) const fn bit(self) -> u8 {
        match self {
            NameClass::Field => 1,
            NameClass::Kind => 2,
            NameClass::Helper => 4,
        }
    }
}

/// The ONE constructor of an engine-synthesised identifier (see [`ENGINE_NS`]); nothing else spells one.
pub fn engine_name(class: NameClass, base: impl std::fmt::Display) -> String {
    if in_user_ns(class) {
        // the paired control of this class: the pre-fix spelling, back in the user namespace
        return format!("{RESERVED_PREFIX}{base}");
    }
    format!("{ENGINE_NS}{base}")
}

/// Is `n` an engine helper (a function the engine appends to the module, exempt from the operation table)?
pub fn is_engine_helper(n: &str) -> bool {
    n.starts_with(engine_name(NameClass::Helper, "").as_str())
}

// K2NS paired controls: the `cfg(test)` mutants that spell one class of engine-synthesised identifier back in the
// user namespace (`__pyths_<base>`, the pre-fix spelling), a bit per [`NameClass`], flipped only in
// `engine_name_controls`; the shipped-path twins are the test-faults compiler faults [`NameClass::fault`].
#[cfg(test)]
thread_local! {
    pub(crate) static NAMES_IN_USER_NS: std::cell::Cell<u8> = const { std::cell::Cell::new(0) };
}

fn in_user_ns(class: NameClass) -> bool {
    #[cfg(test)]
    if NAMES_IN_USER_NS.with(|c| c.get()) & class.bit() != 0 {
        return true;
    }
    fault(class.fault())
}

/// The hidden kind parameter of slot lane `i` (always after the constants): K1 `k`, K2 `k<i>`.
fn kind_param(kernel: Kernel, i: usize) -> String {
    match kernel {
        Kernel::K1 => engine_name(NameClass::Kind, "k"),
        Kernel::K2 => engine_name(NameClass::Kind, format_args!("k{i}")),
    }
}

// ------------------------------------------------------------------------------------------- lanes
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Scalar {
    Int,
    Float,
    Bool,
    /// A.4 A4-E (R-A4-20): a `utf8` wire column / ArgSlot / result, a finished view in the kernel.
    Str,
}

impl Scalar {
    /// The NUMERIC scalars (the M3 helpers are generated once per numeric scalar; the str lane's helpers are
    /// [`str_helper_source`]'s, appended only to a str plan, so a numeric engine module keeps its bytes).
    pub const ALL: [Scalar; 3] = [Scalar::Int, Scalar::Float, Scalar::Bool];

    pub fn name(self) -> &'static str {
        match self {
            Scalar::Int => "int",
            Scalar::Float => "float",
            Scalar::Bool => "bool",
            Scalar::Str => "str",
        }
    }

    pub fn of_name(s: &str) -> Option<Scalar> {
        match s {
            "int" => Some(Scalar::Int),
            "float" => Some(Scalar::Float),
            "bool" => Some(Scalar::Bool),
            "str" => Some(Scalar::Str),
            _ => None,
        }
    }

    fn zero(self) -> &'static str {
        match self {
            Scalar::Int => "0",
            Scalar::Float => "0.0",
            Scalar::Bool => "False",
            Scalar::Str => "\"\"",
        }
    }

    fn truth(self) -> &'static str {
        match self {
            Scalar::Int => "v != 0",
            Scalar::Float => "v != 0.0",
            Scalar::Bool => "v",
            Scalar::Str => "len(v) != 0",
        }
    }

    /// The WASM value type of the scalar (the shipped `to_wasm_type` of int / float / bool; a str is a view
    /// pointer).
    pub fn val_type(self) -> ValType {
        match self {
            Scalar::Int => ValType::I64,
            Scalar::Float => ValType::F64,
            Scalar::Bool | Scalar::Str => ValType::I32,
        }
    }

    /// The result column's wire type tag.
    fn out_tag(self) -> u32 {
        match self {
            Scalar::Int => abi::TAG_INT64,
            Scalar::Float => abi::TAG_FLOAT64,
            Scalar::Bool => abi::TAG_BOOL,
            Scalar::Str => abi::TAG_UTF8,
        }
    }

    /// The ArgSlot type tag of a batch constant of this scalar.
    fn arg_tag(self) -> u32 {
        match self {
            Scalar::Int => abi::TAG_INT64,
            Scalar::Float => abi::TAG_FLOAT64,
            Scalar::Bool => abi::TAG_BOOL,
            Scalar::Str => abi::TAG_UTF8,
        }
    }
}

/// What a missing row of a lane is observed as.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Slot {
    /// No missing observation: a 0 validity bit is a SKIPPED row (D-M3-4) or (float lane) the
    /// `AS_NAN_FLOAT` NaN value.
    Plain,
    /// `None` (an `object` column, `AS_NONE`; or polars `skip_nulls=False`).
    None,
    /// `pd.NA` (`AS_PD_NA`, D-3 b-min).
    Na,
    /// A.4 A4-E (R-A4-20): a `str` lane whose missing object is the float `nan` (`AS_NAN_FLOAT`, pandas-3 `str`
    /// dtype). A float lane never takes it (there `nan` is a VALUE); spelled `str | nan`.
    Nan,
}

impl Slot {
    /// The hidden kind parameter's value for a missing row of this slot (0 is a value row): M3's 1 `None`, 2
    /// `pd.NA`, and A4-E's 3 `nan` (a str lane's float nan object).
    pub fn kind(self) -> i64 {
        match self {
            Slot::Plain => 0,
            Slot::None => 1,
            Slot::Na => 2,
            Slot::Nan => 3,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Lane {
    pub scalar: Scalar,
    pub slot: Slot,
}

impl Lane {
    pub const fn plain(scalar: Scalar) -> Lane {
        Lane {
            scalar,
            slot: Slot::Plain,
        }
    }

    /// The ONE parser of a lane spelling (the Python twin is `pythscribe/data/engine.py::parse_lane`).
    pub fn parse(s: &str) -> Result<Lane, String> {
        let parts: Vec<&str> = s.split('|').map(str::trim).collect();
        let bad = || {
            format!(
                "`{s}` is not a batch lane (int | float | bool | str, optionally `| None` or `| NA`; a str lane also \
                 `| nan`)"
            )
        };
        let scalar = Scalar::of_name(parts[0]).ok_or_else(bad)?;
        let slot = match parts.as_slice() {
            [_] => Slot::Plain,
            [_, "None"] => Slot::None,
            [_, "NA"] => Slot::Na,
            [_, "nan"] if scalar == Scalar::Str => Slot::Nan,
            _ => return Err(bad()),
        };
        Ok(Lane { scalar, slot })
    }

    /// The canonical spelling (the batch row's descriptor).
    pub fn spelling(&self) -> String {
        match self.slot {
            Slot::Plain => self.scalar.name().to_string(),
            Slot::None => format!("{} | None", self.scalar.name()),
            Slot::Na => format!("{} | NA", self.scalar.name()),
            Slot::Nan => format!("{} | nan", self.scalar.name()),
        }
    }
}

/// The kernel kind (N-1): K1 maps one column element-wise; K2 maps the ROWS of a frame, its first parameter
/// projected into one lane per constant-key field.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Kernel {
    K1,
    K2,
}

impl Kernel {
    pub fn name(self) -> &'static str {
        match self {
            Kernel::K1 => "K1",
            Kernel::K2 => "K2",
        }
    }
}

/// A K2 row field key: a column label read with a constant key (`row["a"]`, `row.a`, `row[0]`). pandas 3
/// matches a key against the labels by type AND value (`row[0]` never reaches the label `"0"`), so the key
/// keeps its type.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum RowKey {
    Str(String),
    Int(i64),
}

impl RowKey {
    /// The canonical spelling: a JSON string (`abi::json_string`, the bytes Python's
    /// `json.dumps(key, ensure_ascii=False)` writes) or a decimal int.
    pub fn spelling(&self) -> String {
        match self {
            RowKey::Str(s) => abi::json_string(s),
            RowKey::Int(i) => i.to_string(),
        }
    }

    /// How a refusal names the field: `row["a"]` / `row[0]`.
    fn display(&self, row: &str) -> String {
        format!("{row}[{}]", self.spelling())
    }
}

/// One K2 field of a batch spec / row: `row[<key>]: <lane>`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Field {
    pub key: RowKey,
    pub lane: Lane,
}

impl Field {
    pub fn spelling(&self) -> String {
        format!("row[{}]: {}", self.key.spelling(), self.lane.spelling())
    }

    /// `row[<key>]: <lane>`: the key a JSON string or a decimal int (the canonical spelling is required:
    /// the module row re-spells it, and the host compares the two).
    pub fn parse(s: &str) -> Result<Field, String> {
        let bad = || format!("`{s}` is not a row field (`row[<json str | int>]: <lane>`)");
        let rest = s.strip_prefix("row[").ok_or_else(bad)?;
        let (key, after) = if rest.starts_with('"') {
            let (k, n) = parse_json_string(rest).ok_or_else(bad)?;
            (RowKey::Str(k), &rest[n..])
        } else {
            let end = rest.find(']').ok_or_else(bad)?;
            let digits = &rest[..end];
            let ok = !digits.is_empty()
                && digits
                    .strip_prefix('-')
                    .unwrap_or(digits)
                    .chars()
                    .all(|c| c.is_ascii_digit());
            let v: i64 = if ok {
                digits.parse().map_err(|_| bad())?
            } else {
                return Err(bad());
            };
            (RowKey::Int(v), &rest[end..])
        };
        let lane = after.strip_prefix("]: ").ok_or_else(bad)?;
        let f = Field {
            key,
            lane: Lane::parse(lane)?,
        };
        if f.spelling() != s {
            return Err(format!(
                "`{s}` is not in canonical spelling (`{}`)",
                f.spelling()
            ));
        }
        Ok(f)
    }
}

/// Decode a JSON string literal at the start of `s`: (the string, the bytes consumed). `\uXXXX` escapes
/// (surrogate pairs included) and the named escapes; a lone surrogate or a raw control character is refused.
fn parse_json_string(s: &str) -> Option<(String, usize)> {
    let cs: Vec<(usize, char)> = s.char_indices().collect();
    if cs.first().map(|c| c.1) != Some('"') {
        return None;
    }
    let hex4 = |at: usize| -> Option<u32> {
        let mut v = 0u32;
        for k in 0..4 {
            v = v * 16 + cs.get(at + k)?.1.to_digit(16)?;
        }
        Some(v)
    };
    let mut out = String::new();
    let mut i = 1;
    while i < cs.len() {
        let c = cs[i].1;
        match c {
            '"' => return Some((out, cs[i].0 + 1)),
            '\\' => {
                let e = cs.get(i + 1)?.1;
                i += 2;
                match e {
                    '"' => out.push('"'),
                    '\\' => out.push('\\'),
                    '/' => out.push('/'),
                    'b' => out.push('\u{08}'),
                    'f' => out.push('\u{0c}'),
                    'n' => out.push('\n'),
                    'r' => out.push('\r'),
                    't' => out.push('\t'),
                    'u' => {
                        let hi = hex4(i)?;
                        i += 4;
                        let cp = if (0xD800..0xDC00).contains(&hi) {
                            if cs.get(i)?.1 != '\\' || cs.get(i + 1)?.1 != 'u' {
                                return None;
                            }
                            let lo = hex4(i + 2)?;
                            i += 6;
                            if !(0xDC00..0xE000).contains(&lo) {
                                return None;
                            }
                            0x10000 + ((hi - 0xD800) << 10) + (lo - 0xDC00)
                        } else {
                            hi
                        };
                        out.push(char::from_u32(cp)?);
                    }
                    _ => return None,
                }
                continue;
            }
            c if (c as u32) < 0x20 => return None,
            c => out.push(c),
        }
        i += 1;
    }
    None
}

/// Split `s` at every `;` outside a JSON string (a row key may hold `;`).
fn split_lanes(s: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let (mut start, mut in_str, mut esc) = (0usize, false, false);
    for (i, c) in s.char_indices() {
        if in_str {
            match (esc, c) {
                (true, _) => esc = false,
                (false, '\\') => esc = true,
                (false, '"') => in_str = false,
                _ => {}
            }
        } else if c == '"' {
            in_str = true;
        } else if c == ';' {
            out.push(&s[start..i]);
            start = i + 1;
        }
    }
    out.push(&s[start..]);
    out
}

/// The batch spec. K1: `<target>:<column lane>[;<constant lane>...]`. K2 (`@row`):
/// `<target>@row:[row[<key>]: <lane>;...][<constant lane>;...]` — the projected fields in the projection's order,
/// then the constants (a K2 kernel may read no field and take no constant: `<target>@row:`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EngineSpec {
    pub target: String,
    pub kernel: Kernel,
    /// K1: the column lane, then the constants (M3's shape). K2: the constants only.
    pub lanes: Vec<Lane>,
    /// K2: the projected fields (empty for K1).
    pub fields: Vec<Field>,
}

impl EngineSpec {
    pub fn parse(s: &str) -> Result<EngineSpec, String> {
        let (head, lanes) = s.split_once(':').ok_or_else(|| {
            format!(
                "--engine `{s}`: expected `<function>:<lane>[;<lane>...]` or `<function>@row:...`"
            )
        })?;
        let (target, kernel) = match head.trim().strip_suffix("@row") {
            Some(t) => (t, Kernel::K2),
            None => (head.trim(), Kernel::K1),
        };
        if target.is_empty()
            || !target
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '_')
        {
            return Err(format!("--engine `{s}`: `{target}` is not a function name"));
        }
        let mut fields = Vec::new();
        let mut plain = Vec::new();
        let tokens: Vec<&str> = if kernel == Kernel::K2 && lanes.is_empty() {
            Vec::new()
        } else {
            split_lanes(lanes)
        };
        for tok in tokens {
            if tok.starts_with("row[") {
                if kernel != Kernel::K2 || !plain.is_empty() {
                    return Err(format!(
                        "--engine `{s}`: a row field `{tok}` belongs to a K2 (`@row`) spec, before the constants"
                    ));
                }
                fields.push(Field::parse(tok).map_err(|e| format!("--engine `{s}`: {e}"))?);
            } else {
                plain.push(Lane::parse(tok).map_err(|e| format!("--engine `{s}`: {e}"))?);
            }
        }
        if kernel == Kernel::K1 && plain.is_empty() {
            return Err(format!("--engine `{s}`: no column lane"));
        }
        Ok(EngineSpec {
            target: target.to_string(),
            kernel,
            lanes: plain,
            fields,
        })
    }

    pub fn batch_name(&self) -> String {
        format!("{BATCH_PREFIX}{}", self.target)
    }
}

// ----------------------------------------------------------------------------------------- refusal
/// An engine compile refusal: `reason` is a stable name of the closed set
/// `pythscribe.decorators.REFUSAL_REASON_NAMES` (the CLI prints `error: engine refusal [<reason>]: ...`
/// and the pip build turns it into a `WasmEngineRefusal` with that reason).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EngineRefusal {
    pub reason: &'static str,
    pub message: String,
}

impl std::fmt::Display for EngineRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "engine refusal [{}]: {}", self.reason, self.message)
    }
}

pub const R_NOT_COMPILABLE: &str = "kernel-not-compilable";
pub const R_BINDING: &str = "binding-not-modelled";
pub const R_OP: &str = "engine-op-not-admitted";
pub const R_IMPORT: &str = "engine-import-not-admitted";
/// N-4 (spine M4): a row read that is not a constant-key projection (a dynamic key, a store, the row escaping).
pub const R_ROW_ACCESS: &str = "row-access-not-projected";
/// N-4 (spine M4): `row.<attr>` where `attr` is a `pandas.Series` attribute (the oracle reads the attribute, never
/// the column) or a private name.
pub const R_ROW_ATTR: &str = "row-attribute-collision";
/// N-4 (spine M4 review fold, S1/N-2): the first parameter's ROLE cannot be read from the text -- `p.<attr>(...)`
/// calls an attribute of it, which is an element kernel's scalar method (K1) or a row field (K2: a field holds a
/// value, never a callable). Refused rather than guessed: the spec's fail-closed `role-undetermined` (R-A1-1).
pub const R_ROLE_UNDETERMINED: &str = "role-undetermined";
/// The tag an engine-op-table rejection carries through the drain (`codegen_engine` maps it to [`R_OP`]).
pub const OP_TAG: &str = "[engine-op]";

const ISNAN_SIMPLE: &str =
    "`math.isnan(<expr>)` is modelled on the engine path only for a name or a literal \
     (the engine imports no `math`)";

fn refuse(reason: &'static str, message: impl Into<String>) -> EngineRefusal {
    EngineRefusal {
        reason,
        message: message.into(),
    }
}

// ------------------------------------------------------------------------------------------ plan
/// What the emitter needs to lower an engine module (built by [`specialise`]).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EnginePlan {
    pub target: String,
    pub batch_name: String,
    pub kernel: Kernel,
    /// The wire column lanes, one per InBatch column: K1 the one column; K2 one per projected field.
    pub columns: Vec<Lane>,
    /// The batch constants' lanes (always plain).
    pub consts: Vec<Lane>,
    /// K2: the projected keys, `columns[i]` being `fields[i]`'s lane (empty for K1).
    pub fields: Vec<RowKey>,
    pub ret: Lane,
    /// The columns whose lane is a slot, in column order: each passes one hidden kind parameter after the
    /// constants (K1: `$pyths_k`; K2: `$pyths_k<i>`, [`kind_param`]).
    pub slots: Vec<usize>,
    /// The target's own `kind: scalar` export exists (K1, every lane plain: the `udf.scalar` path).
    pub export_scalar: bool,
    /// E2.2a: the kernel's EXECUTABLE body (after the row projection, before the slot rewrites) produces or
    /// consumes a `str` value (`str_subset::body_builds_str`): a numeric signature that builds text.
    pub str_body: bool,
}

impl EnginePlan {
    /// A.4 A4-E (E-2): the plan binds a `str` lane (a column, a constant or the return): the BOUNDARY fact (the
    /// batch ABI's str layout, the str return helpers and commit, the scalar export's absence).
    pub fn str_lane(&self) -> bool {
        self.columns
            .iter()
            .chain(&self.consts)
            .chain(std::iter::once(&self.ret))
            .any(|l| l.scalar == Scalar::Str)
    }

    /// E2.2a: the plan carries the str MACHINERY (`__strFinish`, the str cells, the per-row reset): a str lane, or a
    /// body that builds text. Every numeric plan whose body builds no text keeps its bytes.
    pub fn str_machinery(&self) -> bool {
        self.str_lane() || self.str_body
    }

    /// The batch row's `params`: K1 the column lane then the constants (M3's spelling); K2 every field
    /// `row[<key>]: <lane>` then the constants.
    pub fn row_params(&self) -> Vec<String> {
        let mut out: Vec<String> = match self.kernel {
            Kernel::K1 => self.columns.iter().map(Lane::spelling).collect(),
            Kernel::K2 => self
                .fields
                .iter()
                .zip(&self.columns)
                .map(|(k, l)| {
                    Field {
                        key: k.clone(),
                        lane: *l,
                    }
                    .spelling()
                })
                .collect(),
        };
        out.extend(self.consts.iter().map(Lane::spelling));
        out
    }
}

/// An intrinsic stub whose body the emitter replaces.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Stub {
    /// `$pyths_refuse_<T>(r: int) -> T`: `global.set __refuse (i32.wrap r); unreachable`.
    Refuse(Scalar),
    /// `$pyths_none_ret_<T>() -> T`: `global.set __none_ret 1; <T zero>`.
    NoneRet(Scalar),
}

pub fn stub_of(name: &str) -> Option<Stub> {
    // A.4 A4-E: the str refusal stub (`$pyths_refuse_str(r) -> str`, a str plan's helpers only)
    if name == engine_name(NameClass::Helper, "refuse_str") {
        return Some(Stub::Refuse(Scalar::Str));
    }
    for s in Scalar::ALL {
        if name == engine_name(NameClass::Helper, format_args!("refuse_{}", s.name())) {
            return Some(Stub::Refuse(s));
        }
        if name == engine_name(NameClass::Helper, format_args!("none_ret_{}", s.name())) {
            return Some(Stub::NoneRet(s));
        }
    }
    None
}

/// The parsed helpers moved into [`ENGINE_NS`] (K2NS): every `def` name and every name the helper bodies read
/// that is spelled with the parse-time prefix `__pyths_` becomes `engine_name(Helper, <rest>)`. The closing check below
/// makes the move total: a helper form this rename does not walk would leave a `__pyths_` identifier behind, and
/// that is an internal error (panic), never a helper left in the user namespace.
fn engine_helpers(helpers: &Module, include_str: bool) -> Vec<Stmt> {
    fn rn(n: &mut String) {
        if let Some(rest) = n.strip_prefix(RESERVED_PREFIX) {
            *n = engine_name(NameClass::Helper, rest);
        }
    }
    fn expr(e: &mut Expr) {
        match &mut e.kind {
            ExprKind::Name(n) => rn(n),
            ExprKind::Call { func, args, .. } => {
                expr(func);
                args.iter_mut().for_each(expr);
            }
            ExprKind::Compare { left, comparisons } => {
                expr(left);
                comparisons.iter_mut().for_each(|(_, x)| expr(x));
            }
            ExprKind::BinOp { left, right, .. } => {
                expr(left);
                expr(right);
            }
            ExprKind::UnaryOp { operand, .. } => expr(operand),
            _ => {}
        }
    }
    fn stmts(b: &mut [Stmt]) {
        for s in b {
            match &mut s.kind {
                StmtKind::FuncDef { name, body, .. } => {
                    rn(name);
                    stmts(body);
                }
                StmtKind::If {
                    test,
                    body,
                    elif_clauses,
                    else_body,
                } => {
                    expr(test);
                    stmts(body);
                    for (t, b) in elif_clauses {
                        expr(t);
                        stmts(b);
                    }
                    if let Some(b) = else_body {
                        stmts(b);
                    }
                }
                StmtKind::Return(Some(x)) | StmtKind::Expr(x) | StmtKind::Raise(Some(x), _) => {
                    expr(x)
                }
                _ => {}
            }
        }
    }
    // A.4 A4-E (E-2): the str-lane helpers join ONLY a str plan's module (a numeric module keeps its bytes)
    let mut out: Vec<Stmt> = helpers
        .body
        .iter()
        .filter(|s| {
            include_str
                || !matches!(&s.kind, StmtKind::FuncDef { name, .. } if is_str_helper_def(name))
        })
        .cloned()
        .collect();
    stmts(&mut out);
    if !in_user_ns(NameClass::Helper) {
        let mut left: Vec<String> = Vec::new();
        walk::walk_stmts(&out, &mut |s| {
            if let StmtKind::FuncDef { name, params, .. } = &s.kind {
                left.extend(
                    std::iter::once(name)
                        .chain(params.iter().map(|p| &p.name))
                        .filter(|n| n.starts_with(RESERVED_PREFIX))
                        .cloned(),
                );
            }
            walk::for_each_stmt_expr(s, &mut |e| {
                walk::walk_expr(e, &mut |x| {
                    if let ExprKind::Name(n) = &x.kind {
                        if n.starts_with(RESERVED_PREFIX) {
                            left.push(n.clone());
                        }
                    }
                })
            });
        });
        assert!(
            left.is_empty(),
            "internal: engine helper identifier(s) {left:?} left in the user namespace (extend `engine_helpers`)"
        );
    }
    out
}

/// The engine helpers, as `.ps` source (parsed by the caller: the CLI owns the parser). Every helper is
/// a plain WASM-eligible scalar `def`; none is exported. The ids are `abi::REFUSAL_REASONS`:
/// 3 `output-unrepresentable`, 5 `na-operation`. The source spells the helpers with the parse-time prefix
/// `__pyths_` (a `$` name cannot be parsed); [`specialise`] moves them into [`ENGINE_NS`] ([`engine_helpers`])
/// before they join the kernel's module.
pub fn helper_source() -> String {
    let mut out = String::new();
    for s in Scalar::ALL {
        let (t, z, truth) = (s.name(), s.zero(), s.truth());
        out.push_str(&format!(
            "def __pyths_refuse_{t}(r: int) -> {t}:\n    return {z}\n\n\
             def __pyths_none_ret_{t}() -> {t}:\n    return {z}\n\n\
             def __pyths_val_{t}(v: {t}, k: int) -> {t}:\n    if k == 1:\n        raise TypeError()\n    if k == 2:\n        return __pyths_refuse_{t}(5)\n    return v\n\n\
             def __pyths_conv_{t}(v: {t}, k: int) -> {t}:\n    if k != 0:\n        raise TypeError()\n    return v\n\n\
             def __pyths_truth_{t}(v: {t}, k: int) -> bool:\n    if k == 1:\n        return False\n    if k == 2:\n        raise TypeError()\n    return {truth}\n\n\
             def __pyths_ret_{t}(v: {t}, k: int) -> {t}:\n    if k == 1:\n        return __pyths_none_ret_{t}()\n    if k == 2:\n        return __pyths_refuse_{t}(3)\n    return v\n\n\
             def __pyths_retplain_{t}(v: {t}, k: int) -> {t}:\n    if k != 0:\n        return __pyths_refuse_{t}(3)\n    return v\n\n\
             def __pyths_noneplain_{t}() -> {t}:\n    return __pyths_refuse_{t}(3)\n\n\
             def __pyths_isnan_{t}(v: {t}, k: int) -> bool:\n    if k != 0:\n        raise TypeError()\n    return v != v\n\n"
        ));
    }
    out.push_str(
        "def __pyths_naguard(k: int) -> int:\n    if k == 2:\n        return __pyths_refuse_int(5)\n    return k\n",
    );
    out.push_str(&str_helper_source());
    out
}

/// The parse-time name prefix of the str-lane helpers (A.4 A4-E): [`engine_helpers`] keeps them only for a str
/// plan ([`EnginePlan::has_str`]), so a numeric engine module never carries one (identical emission).
const STR_HELPER_PREFIX: &str = "__pyths_str_";

/// Is the parse-time helper `name` a str-lane helper (kept only for a str plan)?
fn is_str_helper_def(name: &str) -> bool {
    name.starts_with(STR_HELPER_PREFIX) || name == "__pyths_refuse_str"
}

/// A.4 A4-E (E-3): the str-lane cells of R-A2-5a (requirements R-A4-22, decision Q3), as `.ps` helpers over a
/// (value, kind) pair -- kind 0 value, 1 `None`, 2 `pd.NA`, 3 `nan` ([`Slot::kind`]). Every helper tests the
/// kind BEFORE it reads the value, so a missing row's view (address 0, never finished: D-A7) is never read.
/// Each is an explicit `@wasm` str kernel (R-A4-70: `engine=wasm` is an explicit request), admitted by the typed
/// str checker like any user string function. Refusal ids: 3 `output-unrepresentable`, 5 `na-operation`.
/// The test-faults mutants of V-A4-11 change the generated text (a release build never takes them).
///
/// `__pyths_str_binop(ka, kb)` is THE kind table of `+` and of an ordering, after both operands were evaluated:
/// 0 (two str: the operator runs), 3 (`nan`, `nan`: `+` is `nan`, an ordering is False), a `TypeError` (`None` on either
/// side, `pd.NA` included: `NAType` answers `NotImplemented` to `None`; a `str` against `nan`), or the row refused
/// `na-operation` (`pd.NA` against a str, a float or itself propagates NA, D-3). `+` and the orderings share it because
/// CPython's protocol gives both the same shape on these four objects; the differential grid checks every pair.
fn str_helper_source() -> String {
    let missing_truth = if fault("engine_str_missing_falsy") {
        "False" // mutant (V-A4-11 missing-is-falsy): a nan slot reads falsy
    } else {
        "True"
    };
    let collapsed = fault("engine_str_operand_collapsed");
    // the `(nan, nan)` row of `+` / an ordering: `nan + nan` is `nan`, `nan < nan` is False
    let both_nan = if fault("engine_str_both_missing_raises") {
        "raise TypeError()" // mutant (a4e r1 B1): the row treated as a str against a missing value
    } else {
        "return 3"
    };
    // the mutant `engine_str_cell_at_read` (a4e r1 B2) needs the pre-fold cell back
    let read_cell = if fault("engine_str_cell_at_read") {
        "@wasm\ndef __pyths_str_val(v: str, k: int) -> str:\n    if k == 2:\n        return __pyths_refuse_str(5)\n    \
         if k != 0:\n        raise TypeError()\n    return v\n\n"
    } else {
        ""
    };
    // `or` / `and`: the value and the kind of the SELECTED operand (the operand keeps its observed object)
    let (or_val, or_kind, and_val, and_kind) = if collapsed {
        // mutant (V-A4-11 operand-collapsed): a missing operand read as `''` (falsy, kind 0)
        (
            "    if ka != 0:\n        return b\n    if __pyths_str_truth(a, ka):\n        return a\n    return b\n",
            "    if ka != 0:\n        return kb\n    if __pyths_str_truth(a, ka):\n        return ka\n    return kb\n",
            "    if ka != 0:\n        return \"\"\n    if __pyths_str_truth(a, ka):\n        return b\n    return a\n",
            "    if ka != 0:\n        return 0\n    if __pyths_str_truth(a, ka):\n        return kb\n    return ka\n",
        )
    } else {
        (
            "    if __pyths_str_truth(a, ka):\n        return a\n    return b\n",
            "    if __pyths_str_truth(a, ka):\n        return ka\n    return kb\n",
            "    if __pyths_str_truth(a, ka):\n        return b\n    return a\n",
            "    if __pyths_str_truth(a, ka):\n        return kb\n    return ka\n",
        )
    };
    format!(
        "@wasm\ndef __pyths_refuse_str(r: int) -> str:\n    return \"\"\n\n\
         @wasm\ndef __pyths_str_truth(v: str, k: int) -> bool:\n    if k == 3:\n        return {missing_truth}\n    \
         if k == 1:\n        return False\n    if k == 2:\n        raise TypeError()\n    return len(v) != 0\n\n\
         @wasm\ndef __pyths_str_attr(v: str, k: int) -> str:\n    if k != 0:\n        raise AttributeError()\n    return v\n\n\
         @wasm\ndef __pyths_str_tyerr(v: str, k: int) -> str:\n    if k != 0:\n        raise TypeError()\n    return v\n\n\
         {read_cell}\
         @wasm\ndef __pyths_str_kind(v: str, k: int) -> int:\n    return k\n\n\
         @wasm\ndef __pyths_str_blank(v: str, k: int) -> str:\n    if k != 0:\n        return \"\"\n    return v\n\n\
         def __pyths_str_seqchk(k: int, i: int) -> int:\n    if k != 0:\n        raise TypeError()\n    return i\n\n\
         def __pyths_str_binop(ka: int, kb: int) -> int:\n    if ka == 0 and kb == 0:\n        return 0\n    \
         if ka == 1 or kb == 1:\n        raise TypeError()\n    if ka == 2 or kb == 2:\n        \
         return __pyths_refuse_int(5)\n    if ka == 3 and kb == 3:\n        {both_nan}\n    raise TypeError()\n\n\
         @wasm\ndef __pyths_str_add(a: str, ka: int, b: str, kb: int) -> str:\n    if __pyths_str_binop(ka, kb) != 0:\n        \
         return \"\"\n    return a + b\n\n\
         @wasm\ndef __pyths_str_lt(a: str, ka: int, b: str, kb: int) -> bool:\n    if __pyths_str_binop(ka, kb) != 0:\n        \
         return False\n    return a < b\n\n\
         @wasm\ndef __pyths_str_le(a: str, ka: int, b: str, kb: int) -> bool:\n    if __pyths_str_binop(ka, kb) != 0:\n        \
         return False\n    return a <= b\n\n\
         @wasm\ndef __pyths_str_gt(a: str, ka: int, b: str, kb: int) -> bool:\n    if __pyths_str_binop(ka, kb) != 0:\n        \
         return False\n    return a > b\n\n\
         @wasm\ndef __pyths_str_ge(a: str, ka: int, b: str, kb: int) -> bool:\n    if __pyths_str_binop(ka, kb) != 0:\n        \
         return False\n    return a >= b\n\n\
         def __pyths_str_naraise(k: int) -> int:\n    if k == 2:\n        raise TypeError()\n    return k\n\n\
         @wasm\ndef __pyths_str_text(v: str, k: int) -> str:\n    if k == 3:\n        return \"nan\"\n    \
         if k == 1:\n        return \"None\"\n    if k == 2:\n        return \"<NA>\"\n    return v\n\n\
         @wasm\ndef __pyths_str_ret(v: str, k: int) -> str | None:\n    if k == 1:\n        return None\n    \
         if k != 0:\n        return __pyths_refuse_str(3)\n    return v\n\n\
         @wasm\ndef __pyths_str_retplain(v: str, k: int) -> str:\n    if k != 0:\n        return __pyths_refuse_str(3)\n    return v\n\n\
         @wasm\ndef __pyths_str_noneplain() -> str:\n    return __pyths_refuse_str(3)\n\n\
         @wasm\ndef __pyths_str_eq(a: str, ka: int, b: str, kb: int) -> bool:\n    if ka == 2:\n        \
         return __pyths_refuse_str(5) == b\n    if kb == 2:\n        return __pyths_refuse_str(5) == a\n    \
         if ka == 0 and kb == 0:\n        return a == b\n    return ka == 1 and kb == 1\n\n\
         @wasm\ndef __pyths_str_or(a: str, ka: int, b: str) -> str:\n{or_val}\n\
         @wasm\ndef __pyths_str_or_kind(a: str, ka: int, kb: int) -> int:\n{or_kind}\n\
         @wasm\ndef __pyths_str_and(a: str, ka: int, b: str) -> str:\n{and_val}\n\
         @wasm\ndef __pyths_str_and_kind(a: str, ka: int, kb: int) -> int:\n{and_kind}\n"
    )
}

// -------------------------------------------------------------------------------------- specialise
/// The return lane of an annotation: `T`, `Optional[T]`, `T | None`, `None | T` (T int / float / bool).
pub fn return_lane(ann: Option<&Expr>) -> Result<Lane, EngineRefusal> {
    let ann = ann.ok_or_else(|| {
        refuse(
            R_NOT_COMPILABLE,
            "the kernel has no return annotation; a K1 engine kernel needs one (`-> int` / `-> float` / \
             `-> bool` / `-> str`, optionally `| None`): it selects the output column's dtype",
        )
    })?;
    let name_of = |e: &Expr| match &e.kind {
        ExprKind::Name(n) => Scalar::of_name(n),
        _ => None,
    };
    let is_none = |e: &Expr| {
        matches!(e.kind, ExprKind::NoneLiteral)
            || matches!(&e.kind, ExprKind::Name(n) if n == "None")
    };
    let lane = match &ann.kind {
        ExprKind::Name(_) => name_of(ann).map(Lane::plain),
        ExprKind::Subscript { value, index, .. } => match &value.kind {
            ExprKind::Name(o) if o == "Optional" => name_of(index).map(|s| Lane {
                scalar: s,
                slot: Slot::None,
            }),
            _ => None,
        },
        ExprKind::BinOp {
            left,
            op: BinOp::BitOr,
            right,
        } => if is_none(right) {
            name_of(left)
        } else if is_none(left) {
            name_of(right)
        } else {
            None
        }
        .map(|s| Lane {
            scalar: s,
            slot: Slot::None,
        }),
        _ => None,
    };
    lane.ok_or_else(|| {
        refuse(
            R_NOT_COMPILABLE,
            "the return annotation is not a K1 lane (int / float / bool / str, optionally `| None`); a union \
             return is not supported yet",
        )
    })
}

/// The checks every engine target shares (K1 and K2): no reserved name in the kernel source, the target is
/// a top-level non-async `def` whose parameters bind positionally. Returns the target's index, its params and
/// body, its return annotation, the module's top-level names and the def's span.
#[allow(clippy::type_complexity)]
fn locate_target<'m>(
    module: &'m Module,
    target: &str,
) -> Result<
    (
        usize,
        &'m [Param],
        &'m [Stmt],
        Option<&'m Expr>,
        BTreeSet<String>,
        Span,
    ),
    EngineRefusal,
> {
    let mut top_names: BTreeSet<String> = BTreeSet::new();
    for s in &module.body {
        let name = match &s.kind {
            StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => Some(name.clone()),
            _ => None,
        };
        if let Some(n) = name {
            if n.starts_with(RESERVED_PREFIX) {
                return Err(refuse(
                    R_NOT_COMPILABLE,
                    format!("the name `{n}` is reserved by the engine (`{RESERVED_PREFIX}*`); rename it"),
                ));
            }
            top_names.insert(n);
        }
    }
    let idx = module
        .body
        .iter()
        .position(|s| matches!(&s.kind, StmtKind::FuncDef { name, .. } if *name == target))
        .ok_or_else(|| {
            refuse(
                R_NOT_COMPILABLE,
                format!("no top-level `def {target}` in the kernel source"),
            )
        })?;
    let StmtKind::FuncDef {
        name,
        params,
        body,
        return_type,
        is_async,
        ..
    } = &module.body[idx].kind
    else {
        unreachable!()
    };
    if *is_async {
        return Err(refuse(R_NOT_COMPILABLE, format!("`{name}` is async")));
    }
    if let Some(p) = params
        .iter()
        .find(|p| p.is_args || p.is_kwargs || p.kw_only)
    {
        return Err(refuse(
            R_BINDING,
            format!(
                "parameter `{}` of `{name}` is *args / **kwargs / keyword-only; an engine kernel binds its \
                 parameters positionally (the column or the row, then the constants)",
                p.name
            ),
        ));
    }
    if params.iter().any(|p| p.name.starts_with(RESERVED_PREFIX)) {
        return Err(refuse(
            R_NOT_COMPILABLE,
            "a parameter name uses the reserved `__pyths_` prefix",
        ));
    }
    // a leading docstring is inert in CPython (an expression statement evaluated and dropped): not part of the kernel
    let body: &[Stmt] = match body.first().map(|s| &s.kind) {
        Some(StmtKind::Expr(Expr {
            kind: ExprKind::StringLiteral(_),
            ..
        })) => &body[1..],
        _ => body,
    };
    Ok((
        idx,
        params,
        body,
        return_type.as_ref(),
        top_names,
        module.body[idx].span,
    ))
}

/// The K2 projection query (`pyths compile --engine-project <fn>`, the runtime's ONE source of the fields it
/// reads, spine M4 D-M4-2): the target's projected keys in first-occurrence order and its constant count.
/// It runs THE projection pass [`project_row`], the one the K2 compile runs.
pub fn project(module: &Module, target: &str) -> Result<(Vec<RowKey>, usize), EngineRefusal> {
    project_with_attributes(module, target).map(|(keys, consts, _)| (keys, consts))
}

/// [`project`] plus the ATTRIBUTE-FORM reads the projection admitted: every `<row>.<name>` read as a field, by
/// name, in first-occurrence order. Whether `row.<name>` reads the column is decided by the type of the row at
/// call time (CPython `slot_tp_getattr_hook`: the class attribute found by `_PyType_Lookup` first, pandas'
/// `NDFrame.__getattr__` only when there is none), i.e. by the INSTALLED pandas' `Series` class, which differs
/// between pandas versions and can gain accessors at run time; the projection refuses only the names that are an
/// attribute on every supported pandas ([`series_attr`]) and private names, and reports the rest for the host to
/// decide against the live class (`pythscribe.data.engine.row_attribute_collision`).
pub fn project_with_attributes(
    module: &Module,
    target: &str,
) -> Result<(Vec<RowKey>, usize, Vec<String>), EngineRefusal> {
    let (_, params, body, _, _, _) = locate_target(module, target)?;
    if params.is_empty() {
        return Err(refuse(
            R_BINDING,
            format!("`{target}` takes no parameter; a row kernel's first parameter is the row"),
        ));
    }
    let p = project_row(params, body)?;
    let attributes = if fault("engine_project_attr_unreported") {
        Vec::new() // the paired control: the attribute form is not reported (a polars `row.k` would compile)
    } else {
        p.attributes
    };
    Ok((p.keys, params.len() - 1, attributes))
}

/// D-11 + the Optional tagged slot: the module with the target specialised to the observed lanes and the
/// engine helpers appended, plus the emitter's plan. K2 (spine M4): the row parameter is projected first
/// ([`project_row`]), and every projected field is a lane.
pub fn specialise(
    module: &Module,
    helpers: &Module,
    spec: &EngineSpec,
) -> Result<(Module, EnginePlan), EngineRefusal> {
    specialise_route(
        module,
        helpers,
        spec,
        BodyText::Decide,
        &std::cell::Cell::new(false),
    )
}

/// The admission route of a kernel whose only `str` is in its body (no str lane).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum BodyText {
    /// `str_subset::body_builds_str` decides (a body that builds text takes the typed str admission)
    Decide,
    /// the merge base's route: the numeric admission, whatever the body holds
    Never,
}

/// [`specialise`] on a chosen route. `body_text` is set, as soon as the fact is known, to "the classifier sent this
/// kernel to the str admission for its BODY alone" (a str lane, or a planted `str_body` mutant, leaves it `false`):
/// the one set of kernels whose refusal `codegen_engine_with` re-derives.
pub(crate) fn specialise_route(
    module: &Module,
    helpers: &Module,
    spec: &EngineSpec,
    route: BodyText,
    body_text: &std::cell::Cell<bool>,
) -> Result<(Module, EnginePlan), EngineRefusal> {
    let (idx, params, body, return_type, top_names, span) = locate_target(module, &spec.target)?;
    let orig_body: &[Stmt] = body;
    let name = spec.target.as_str();
    // `math.<attr>` is the math module's only while the function does not bind `math` itself: with a parameter or
    // a local of that name CPython reads the attribute from that value (an AttributeError for a number), and the
    // kernel has no lowering for it. Decided here, before any `math.*` form is rewritten or lowered.
    if pyths_hir::wasm_analysis::binds_locally(params, body, "math") && reads_math_attribute(body) {
        return Err(refuse(
            R_BINDING,
            format!(
                "`{name}` binds `math` locally (a parameter or a local), so `math.<attribute>` in it is an attribute \
                 of that value and not of the math module; this is not modelled on the engine path (rename the \
                 local)"
            ),
        ));
    }
    let ret = return_lane(return_type)?;
    #[allow(clippy::type_complexity)]
    let (columns, consts, fields, col_params, const_params, body): (
        Vec<Lane>,
        Vec<Lane>,
        Vec<RowKey>,
        Vec<(String, String)>,
        &[Param],
        Vec<Stmt>,
    ) = match spec.kernel {
        Kernel::K1 => {
            if params.len() != spec.lanes.len() {
                return Err(refuse(
                    R_BINDING,
                    format!(
                        "`{name}` takes {} parameter(s) but the batch binds {} (the column and {} constant(s))",
                        params.len(),
                        spec.lanes.len(),
                        spec.lanes.len() - 1
                    ),
                ));
            }
            (
                vec![spec.lanes[0]],
                spec.lanes[1..].to_vec(),
                Vec::new(),
                vec![(params[0].name.clone(), params[0].name.clone())],
                &params[1..],
                body.to_vec(),
            )
        }
        Kernel::K2 => {
            if params.is_empty() {
                return Err(refuse(
                    R_BINDING,
                    format!(
                        "`{name}` takes no parameter; a row kernel's first parameter is the row"
                    ),
                ));
            }
            if params.len() - 1 != spec.lanes.len() {
                return Err(refuse(
                    R_BINDING,
                    format!(
                        "`{name}` takes {} constant parameter(s) after the row but the batch binds {}",
                        params.len() - 1,
                        spec.lanes.len()
                    ),
                ));
            }
            let p = project_row(params, body)?;
            let want: Vec<&RowKey> = spec.fields.iter().map(|f| &f.key).collect();
            if p.keys.iter().collect::<Vec<_>>() != want {
                // the host reads exactly the projection's fields (D-M4-2): a different set is a host bug
                return Err(refuse(
                    R_BINDING,
                    format!(
                        "the batch binds the fields [{}] but `{name}` reads [{}] (the projection); refused",
                        spec.fields
                            .iter()
                            .map(|f| f.key.display(&p.row))
                            .collect::<Vec<_>>()
                            .join(", "),
                        p.keys
                            .iter()
                            .map(|k| k.display(&p.row))
                            .collect::<Vec<_>>()
                            .join(", ")
                    ),
                ));
            }
            let cols = spec.fields.iter().map(|f| f.lane).collect();
            let names = p
                .keys
                .iter()
                .enumerate()
                .map(|(i, k)| (field_var(i), k.display(&p.row)))
                .collect();
            (
                cols,
                spec.lanes.clone(),
                p.keys,
                names,
                &params[1..],
                p.body,
            )
        }
    };
    // V-A1-2's paired control (test-faults builds only): a deliberately wrong kernel, the UDF's `+ 1` compiled as
    // `+ 2` in every `return` of the (projected) body, so the engine=wasm == engine="python" equality must fail
    #[cfg(feature = "test-faults")]
    let body = if fault("engine_wrong_kernel") {
        wrong_kernel(body)
    } else {
        body
    };
    // the rewrite's reserved prefix is the str checker's (one spelling)
    debug_assert_eq!(
        STR_ITER_SEQ,
        pyths_hir::wasm_analysis::str_subset::STR_ITER_SEQ
    );
    // E9: `try` / `except` / `else` in CPython's own form, before every other pass reads the body
    let body = if fault("engine_try_else_dropped") {
        body
    } else {
        desugar_try_else(body, &mut 0)
    };
    // E9 (the `rs.luhn_int` shape): `reversed(s)` / `enumerate(s)` / `enumerate(reversed(s))` over a str, unless the
    // module or the function rebinds one of the builtins the rewrite reads
    let shadowed = ["enumerate", "reversed", "len", "range"].iter().any(|b| {
        top_names.contains(*b)
            || pyths_hir::wasm_analysis::binds_locally(&[], &module.body, b)
            || pyths_hir::wasm_analysis::binds_locally(params, orig_body, b)
    });
    let body = if shadowed || fault("engine_str_iter_dropped") {
        body
    } else {
        desugar_str_iter(body, &mut 0)
    };
    if let Some((j, l)) = consts
        .iter()
        .enumerate()
        .find(|(_, l)| l.slot != Slot::Plain)
    {
        return Err(refuse(
            R_BINDING,
            format!(
                "constant parameter `{}` cannot be the lane `{}` (a batch constant is a plain int / float / bool)",
                const_params[j].name,
                l.spelling()
            ),
        ));
    }
    let kernel = spec.kernel;
    let kind_name = |i: usize| kind_param(kernel, i);
    // A.4 A4-E (E-2): a plan that binds a str lane (column, constant or return)
    let str_lane = columns
        .iter()
        .chain(&consts)
        .chain(std::iter::once(&ret))
        .any(|l| l.scalar == Scalar::Str);
    // E2.2a: the body builds text -- decided on the PROJECTED body (a K2 field key is the host's lookup), before
    // every slot rewrite (whose synthesised forms are not user values), with the parameters typed from the lanes
    let mut classified = false;
    let str_body = if route == BodyText::Never {
        false
    } else if fault("engine_str_body_always") {
        true // mutant (d): every plan carries the string machinery
    } else if fault("engine_str_body_ignored") {
        false // mutant (e): E1's lane-only rule
    } else if fault("engine_str_body_pre_projection") {
        // mutant (j): revision 2's predicate, on the ORIGINAL body
        let orig_params: Vec<(String, Type)> = match kernel {
            Kernel::K1 => vec![(params[0].name.clone(), lane_type(&columns[0]))],
            Kernel::K2 => Vec::new(),
        };
        let rt = lane_type(&ret);
        let sigs = user_sigs(module);
        pyths_hir::wasm_analysis::str_subset::touches_str(&orig_params, &rt, orig_body)
            || pyths_hir::wasm_analysis::str_subset::sees_str(
                name,
                &orig_params,
                &rt,
                orig_body,
                &sigs,
            )
    } else {
        let mut typed_params: Vec<(String, Type)> = match kernel {
            Kernel::K1 => vec![(col_params[0].0.clone(), lane_type(&columns[0]))],
            Kernel::K2 => columns
                .iter()
                .enumerate()
                .map(|(i, l)| (field_var(i), lane_type(l)))
                .collect(),
        };
        typed_params.extend(
            const_params
                .iter()
                .zip(&consts)
                .map(|(p, l)| (p.name.clone(), lane_type(l))),
        );
        use pyths_hir::wasm_analysis::str_subset::{body_builds_str_with, BodyStrMutant};
        let mutant = if fault("engine_str_body_counts_docstring") {
            BodyStrMutant::CountsDocstring
        } else if fault("engine_str_body_counts_containers") {
            BodyStrMutant::CountsContainers
        } else if fault("engine_str_body_partial_scan") {
            BodyStrMutant::PartialScan
        } else {
            classified = true;
            BodyStrMutant::None
        };
        body_builds_str_with(
            name,
            &typed_params,
            &lane_type(&ret),
            &body,
            &user_sigs(module),
            crate::engine_admission_faults(),
            mutant,
        )
    };
    let has_str = str_lane || str_body;
    body_text.set(classified && str_body && !str_lane);
    let mut slot_vars = Vec::new();
    let mut str_slots = Vec::new();
    let mut slots = Vec::new();
    for (i, l) in columns.iter().enumerate() {
        if l.slot != Slot::Plain {
            slots.push(i);
            if l.scalar == Scalar::Str {
                if fault("engine_str_missing_empty") {
                    // mutant (V-A4-11 annotation-trust): the slot typed from the annotation -- a plain `str`
                    // parameter, its missing rows loaded as `''` (the batch entry's twin of this mutant)
                    continue;
                }
                // A.4 A4-E: a str slot is desugared by the str cells (`str_slots`), before the numeric `Rw`
                str_slots.push(str_slots::StrSlot::param(
                    col_params[i].0.clone(),
                    kind_name(i),
                    col_params[i].1.clone(),
                ));
                if fault("engine_str_slot_refused") {
                    // mutant (V-A4-11 over-refusal): every str slot lane refused
                    return Err(refuse(
                        R_BINDING,
                        format!("the str slot lane `{}` (over-refusal mutant)", l.spelling()),
                    ));
                }
                continue;
            }
            slot_vars.push(SlotVar {
                name: col_params[i].0.clone(),
                scalar: l.scalar,
                kind: kind_name(i),
                display: col_params[i].1.clone(),
            });
        }
    }
    let typed = |name: &str, scalar: Scalar, sp: Span, src: Option<&Param>| -> Param {
        match src {
            Some(p) => Param {
                annotation: Some(Box::new(Expr::name(scalar.name(), p.span))),
                ..p.clone()
            },
            None => Param {
                name: name.to_string(),
                annotation: Some(Box::new(Expr::name(scalar.name(), sp))),
                default: None,
                is_args: false,
                is_kwargs: false,
                kw_only: false,
                pos_only: false,
                span: sp,
            },
        }
    };
    // the parameters, typed from the OBSERVATION (D-11): the column(s), the constants, the hidden kinds
    let mut new_params: Vec<Param> = match kernel {
        Kernel::K1 => vec![typed(
            &params[0].name,
            columns[0].scalar,
            span,
            Some(&params[0]),
        )],
        Kernel::K2 => columns
            .iter()
            .enumerate()
            .map(|(i, l)| typed(&field_var(i), l.scalar, span, None))
            .collect(),
    };
    new_params.extend(
        const_params
            .iter()
            .zip(&consts)
            .map(|(p, l)| typed(&p.name, l.scalar, span, Some(p))),
    );
    for i in &slots {
        new_params.push(typed(&kind_name(*i), Scalar::Int, span, None));
    }
    // A.4 A4-E (E-3): the str cells first (they consume every str slot use), then the numeric slot desugarer.
    let body = if str_slots.is_empty() {
        body
    } else {
        str_slots::StrRw::new(str_slots, &top_names, ret, span).body(&body)?
    };
    // the `is None` folding of a non-slot NAME (M3: in a numeric kernel every value is an int / float / bool) is
    // sound in a str plan only for the PARAMETERS (a lane value or a constant is never None); a str plan's local
    // may be a `str | None` (A4-O), so its `is None` stays for the typed checker
    // E2.2a: read from the machinery fact WITH the decorator (S1 / S2 move together); mutant (g): the lane fact
    let fold_str = if fault("engine_fold_lane_only") {
        str_lane
    } else {
        has_str
    };
    let fold = fold_str.then(|| new_params.iter().map(|p| p.name.clone()).collect());
    let rw = Rw {
        slots: slot_vars,
        ret,
        user_defs: &top_names,
        span,
        fold,
    };
    let mut new_body = rw.stmts(&body)?;
    new_body.push(rw.none_return(span));
    let mut out = module.clone();
    let return_type = if ret.scalar == Scalar::Str && ret.slot == Slot::None {
        // A.4 A4-R's `str | None` return (the view or 0); the batch entry reads 0 as `None`
        Expr::new(
            ExprKind::BinOp {
                left: Box::new(Expr::name("str", span)),
                op: BinOp::BitOr,
                right: Box::new(Expr::new(ExprKind::NoneLiteral, span)),
            },
            span,
        )
    } else {
        Expr::name(ret.scalar.name(), span)
    };
    out.body[idx] = Stmt::new(
        StmtKind::FuncDef {
            source_name: None,
            name: name.to_string(),
            params: new_params,
            body: new_body,
            // A.4 R-A4-70 (decision Q1): `engine=wasm` IS an explicit request -- a str plan's target is admitted
            // by the typed str checker exactly as a `@wasm` string function; a numeric plan keeps no decorator
            decorator_list: if has_str {
                vec![Expr::name("wasm", span)]
            } else {
                Vec::new()
            },
            return_type: Some(return_type),
            is_async: false,
        },
        span,
    );
    // the str RETURN helpers and the scalar export are boundary facts: keyed on the str lane (E2.2a S3 / S4)
    out.body.extend(engine_helpers(helpers, str_lane));
    let export_scalar = kernel == Kernel::K1
        && !str_lane
        && !(fault("engine_str_body_drops_scalar_export") && has_str)
        && columns.iter().chain(&consts).all(|l| l.slot == Slot::Plain)
        && ret.slot == Slot::Plain;
    let plan = EnginePlan {
        target: spec.target.clone(),
        batch_name: spec.batch_name(),
        kernel,
        columns,
        consts,
        fields,
        ret,
        slots,
        export_scalar,
        str_body,
    };
    Ok((out, plan))
}

/// The HIR type of an observed lane (E2.2a: the parameters `str_body` is typed from). A slot lane is typed by its
/// value: the fact asks which VALUES the body builds, and a missing row is decided by the slot rewrites.
fn lane_type(l: &Lane) -> Type {
    match (l.scalar, l.slot) {
        (Scalar::Str, Slot::None) => Type::Optional(Box::new(Type::Str)),
        (Scalar::Int, _) => Type::Int,
        (Scalar::Float, _) => Type::Float,
        (Scalar::Bool, _) => Type::Bool,
        (Scalar::Str, _) => Type::Str,
    }
}

/// The module's user function signatures from their annotations (the str typer's callee table: a call of a user
/// function returning `str` is a str value, plan A-4).
fn user_sigs(
    module: &Module,
) -> std::collections::HashMap<String, pyths_hir::wasm_analysis::str_subset::Sig> {
    use pyths_hir::wasm_analysis::str_subset::{resolve_return, Sig};
    module
        .body
        .iter()
        .filter_map(|s| match &s.kind {
            StmtKind::FuncDef {
                name,
                params,
                return_type,
                ..
            } => Some((
                name.clone(),
                Sig {
                    params: params
                        .iter()
                        .map(|p| {
                            p.annotation
                                .as_deref()
                                .map(pyths_types::types::resolve_type)
                                .unwrap_or(Type::Any)
                        })
                        .collect(),
                    ret: return_type
                        .as_ref()
                        .map(resolve_return)
                        .unwrap_or(Type::Any),
                },
            )),
            _ => None,
        })
        .collect()
}

/// The K2 field variable of projected field `i` (an [`ENGINE_NS`] name: no user binding can spell it).
pub(crate) fn field_var(i: usize) -> String {
    engine_name(NameClass::Field, format_args!("f{i}"))
}

// --------------------------------------------------------------------------------- the projection
/// The public attribute names that `pandas.Series` has on EVERY supported pandas minor (2.2.x and 3.0.x; bound, on
/// each pip leg, by the pip test `test_m4_projection.py`: every name is an attribute of the live `Series`):
/// `row.<name>` reads the attribute on every supported pandas, never the column, so the projection refuses each. A
/// name that is an attribute on only SOME versions is admitted here and reported ([`project_with_attributes`]):
/// the host decides it against the installed pandas.
const SERIES_ATTRS: &str = include_str!("series_attrs.txt");

/// Test fault `engine_row_attrs_union`: the UNION table over the supported minors (pandas 2.2's
/// `Series`-only names and pandas 3.0's `from_arrow` refused on every pandas) -- the paired control of the
/// per-version decision.
const SERIES_ATTRS_UNION_EXTRA: &[&str] = &[
    "backfill",
    "bool",
    "first",
    "from_arrow",
    "last",
    "pad",
    "ravel",
    "swapaxes",
    "view",
];

fn series_attr(name: &str) -> bool {
    SERIES_ATTRS
        .lines()
        .any(|l| !l.starts_with('#') && l.trim() == name)
        || (fault("engine_row_attrs_union") && SERIES_ATTRS_UNION_EXTRA.contains(&name))
}

/// The projected row kernel: the row parameter's name, the keys in first-occurrence order, and the body with
/// every field read replaced by its field variable (`$pyths_f<i>`) and every row-local alias removed.
struct Projection {
    row: String,
    keys: Vec<RowKey>,
    body: Vec<Stmt>,
    /// the attribute-form field reads (`row.<name>`), by name, first occurrence first
    attributes: Vec<String>,
}

/// THE N-4 projection (spine M4 D-M4-2/D-M4-10): the first parameter is the row. `row[<str | int literal>]`
/// and `row.<attr>` are field reads; `row.<attr>` with `attr` a `pandas.Series` attribute or a private name is
/// refused [`R_ROW_ATTR`]; every other mention of the row is refused [`R_ROW_ACCESS`] (a closing walk over
/// the whole rewritten body makes the rule closed-world whatever expression form holds the mention). A local
/// bound EXACTLY ONCE, by a top-level `n = <field read>` with no earlier mention of `n`, is an alias of the
/// field (D-M4-10).
fn project_row(params: &[Param], body: &[Stmt]) -> Result<Projection, EngineRefusal> {
    let row = params[0].name.clone();
    let mut pj = Proj {
        row: row.clone(),
        keys: Vec::new(),
        aliases: std::collections::BTreeMap::new(),
        attributes: std::cell::RefCell::new(Vec::new()),
    };
    let mut out = Vec::new();
    for (i, st) in body.iter().enumerate() {
        if let StmtKind::Assign { targets, value } = &st.kind {
            if let [Expr {
                kind: ExprKind::Name(n),
                ..
            }] = targets.as_slice()
            {
                if let Some(key) = pj.access(value)? {
                    let once = binding_sites(n, params, body) == 1;
                    if once && *n != row && !mentions_name(&body[..i], n) {
                        pj.key_index(&key); // the field is read here (first-occurrence order)
                        pj.aliases.insert(n.clone(), key);
                        continue;
                    }
                }
            }
        }
        out.push(pj.stmt(st)?);
    }
    if mentions_name(&out, &row) {
        return Err(refuse(
            R_ROW_ACCESS,
            format!(
                "the row `{row}` is used other than as `{row}[\"<column>\"]` / `{row}.<column>` (inside a \
                 container, a comprehension, a lambda, an f-string or a nested scope); a row kernel reads only \
                 constant-key fields"
            ),
        ));
    }
    // the closed world holds for every ALIAS too (review fold S2): an alias statement is removed and its name is
    // rewritten only inside the forms `Proj::expr` walks, so a mention left in any other form (a container, a
    // comprehension, a lambda, an f-string, `:=`, a starred / slice form, ...) would be an UNBOUND name in the
    // projected body (read as a same-named module constant: a silent wrong value). Refused here, by the projection.
    if !fault("engine_alias_unchecked") {
        if let Some((n, k)) = pj.aliases.iter().find(|(n, _)| mentions_name(&out, n)) {
            return Err(refuse(
                R_ROW_ACCESS,
                format!(
                    "`{n}` (the field `{}`) is used inside a form a row kernel does not project (a container, a \
                     comprehension, a lambda, an f-string, `:=`, a starred or slice form, a nested scope); a row \
                     kernel reads its fields in arithmetic, comparisons, calls and conditionals only",
                    k.display(&row)
                ),
            ));
        }
    }
    Ok(Projection {
        row,
        keys: pj.keys,
        body: out,
        attributes: pj.attributes.into_inner(),
    })
}

/// How many times `n` is BOUND in the function (its parameters, every assignment / loop / `with` / `except`
/// target, `del`, `global` / `nonlocal`, a nested `def` / `class` / import of that name; a binding inside an
/// expression scope -- lambda parameter, comprehension target, `:=` -- counts as many, so such a name is never
/// an alias).
fn binding_sites(n: &str, params: &[Param], body: &[Stmt]) -> usize {
    let mut count = params.iter().filter(|p| p.name == n).count();
    let in_target = |t: &Expr| {
        let mut hit = false;
        walk::walk_expr(t, &mut |x| {
            if matches!(&x.kind, ExprKind::Name(m) if m == n) {
                hit = true;
            }
        });
        hit
    };
    walk::walk_stmts(body, &mut |s| {
        let bound = match &s.kind {
            StmtKind::Assign { targets, .. } => targets.iter().any(in_target),
            StmtKind::AugAssign { target, .. } | StmtKind::AnnAssign { target, .. } => {
                in_target(target)
            }
            StmtKind::For { target, .. } => in_target(target),
            StmtKind::Del(ts) => ts.iter().any(in_target),
            StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => name == n,
            StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => ns.iter().any(|m| m == n),
            StmtKind::Try { handlers, .. } => handlers.iter().any(|h| h.name.as_deref() == Some(n)),
            StmtKind::With { .. }
            | StmtKind::Import { .. }
            | StmtKind::ImportFrom { .. }
            | StmtKind::Match { .. } => mentions_name(std::slice::from_ref(s), n),
            _ => false,
        };
        if bound {
            count += 1;
        }
        walk::for_each_stmt_expr(s, &mut |e| {
            walk::walk_expr(e, &mut |x| match &x.kind {
                ExprKind::Lambda { params, .. } if params.iter().any(|p| p.name == n) => count += 2,
                ExprKind::NamedExpr { target, .. } if in_target(target) => count += 2,
                ExprKind::ListComp { generators, .. }
                | ExprKind::SetComp { generators, .. }
                | ExprKind::GeneratorExp { generators, .. }
                | ExprKind::DictComp { generators, .. }
                    if generators.iter().any(|g| in_target(&g.target)) =>
                {
                    count += 2
                }
                _ => {}
            })
        });
    });
    count
}

/// Does any statement of `b` mention the name `n` (a read, a target, a handler / def / class / global name, a
/// lambda parameter)?
fn mentions_name(b: &[Stmt], n: &str) -> bool {
    let mut hit = false;
    walk::walk_stmts(b, &mut |x| {
        walk::for_each_stmt_expr(x, &mut |e| {
            walk::walk_expr(e, &mut |y| match &y.kind {
                ExprKind::Name(m) if m == n => hit = true,
                ExprKind::Lambda { params, .. } if params.iter().any(|p| p.name == n) => hit = true,
                _ => {}
            })
        });
        match &x.kind {
            StmtKind::Try { handlers, .. } => {
                hit |= handlers.iter().any(|h| h.name.as_deref() == Some(n));
            }
            StmtKind::FuncDef { name, params, .. } => {
                hit |= name == n || params.iter().any(|p| p.name == n);
            }
            StmtKind::ClassDef { name, .. } => hit |= name == n,
            StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => hit |= ns.iter().any(|m| m == n),
            _ => {}
        }
    });
    hit
}

struct Proj {
    row: String,
    keys: Vec<RowKey>,
    aliases: std::collections::BTreeMap<String, RowKey>,
    /// every `row.<name>` admitted as a field read (the host decides it against the live `Series` class)
    attributes: std::cell::RefCell<Vec<String>>,
}

impl Proj {
    fn is_row(&self, e: &Expr) -> bool {
        matches!(&e.kind, ExprKind::Name(n) if *n == self.row)
    }

    fn key_index(&mut self, k: &RowKey) -> usize {
        match self.keys.iter().position(|x| x == k) {
            Some(i) => i,
            None => {
                self.keys.push(k.clone());
                self.keys.len() - 1
            }
        }
    }

    /// `e` as a field read: `row[<literal>]`, `row.<attr>`, or an alias name. None when `e` is not one.
    fn access(&self, e: &Expr) -> Result<Option<RowKey>, EngineRefusal> {
        let row = &self.row;
        match &e.kind {
            ExprKind::Subscript {
                value,
                index,
                optional,
            } if self.is_row(value) => {
                let key = match &index.kind {
                    ExprKind::StringLiteral(s) => Some(RowKey::Str(s.clone())),
                    ExprKind::IntLiteral(v) => i64::try_from(*v).ok().map(RowKey::Int),
                    ExprKind::UnaryOp {
                        op: UnaryOp::Neg,
                        operand,
                    } => match &operand.kind {
                        ExprKind::IntLiteral(v) => i64::try_from(-*v).ok().map(RowKey::Int),
                        _ => None,
                    },
                    _ => None,
                };
                match key {
                    Some(k) if !*optional => Ok(Some(k)),
                    _ => Err(refuse(
                        R_ROW_ACCESS,
                        format!(
                            "`{row}[...]` with a key that is not a str or int literal (a dynamic key, a slice, a \
                             float / bool / bytes key, `?[`) is not a projection; a row kernel reads \
                             `{row}[\"<column>\"]` with a constant key"
                        ),
                    )),
                }
            }
            ExprKind::Attribute {
                value,
                attr,
                optional,
            } if self.is_row(value) => {
                if attr.starts_with('_')
                    || (series_attr(attr) && !fault("engine_row_attr_unchecked"))
                {
                    return Err(refuse(
                        R_ROW_ATTR,
                        format!(
                            "`{row}.{attr}` reads the pandas.Series attribute `{attr}` of the row (engine=\"python\" \
                             never sees a column through it); write `{row}[\"{attr}\"]` for a column named `{attr}` \
                            "
                        ),
                    ));
                }
                if *optional {
                    return Err(refuse(
                        R_ROW_ACCESS,
                        format!("`{row}?.{attr}` is not a projection"),
                    ));
                }
                let mut seen = self.attributes.borrow_mut();
                if !seen.iter().any(|a| a == attr) {
                    seen.push(attr.clone());
                }
                Ok(Some(RowKey::Str(attr.clone())))
            }
            ExprKind::Name(n) => Ok(self.aliases.get(n).cloned()),
            _ => Ok(None),
        }
    }

    fn field(&mut self, k: &RowKey, sp: Span) -> Expr {
        let i = self.key_index(k);
        Expr::name(field_var(i), sp)
    }

    fn escape(&self, what: &str) -> EngineRefusal {
        let row = &self.row;
        refuse(
            R_ROW_ACCESS,
            format!(
                "the row `{row}` {what}; a row kernel reads only constant-key fields `{row}[\"<column>\"]` / \
                 `{row}.<column>` (the row never escapes, is never iterated, stored into or rebound)"
            ),
        )
    }

    fn role_undetermined(&self, func: &Expr) -> EngineRefusal {
        let row = &self.row;
        let attr = match &func.kind {
            ExprKind::Attribute { attr, .. } => attr.as_str(),
            _ => "?",
        };
        refuse(
            R_ROLE_UNDETERMINED,
            format!(
                "`{row}.{attr}(...)` calls an attribute of the first parameter `{row}`: an element kernel's scalar \
                 method (K1) or a row field (K2, where a field holds a value and is never called) -- the kernel's \
                 kind cannot be read from the text, so it is refused rather than guessed"
            ),
        )
    }

    fn expr(&mut self, e: &Expr) -> Result<Expr, EngineRefusal> {
        if let Some(k) = self.access(e)? {
            return Ok(self.field(&k, e.span));
        }
        let sp = e.span;
        let b = |p: &mut Proj, x: &Expr| -> Result<Box<Expr>, EngineRefusal> {
            Ok(Box::new(p.expr(x)?))
        };
        let kind = match &e.kind {
            ExprKind::Name(n) if *n == self.row => {
                return Err(self
                    .escape("is used as a value (passed, returned, bound, compared or iterated)"))
            }
            ExprKind::BinOp { left, op, right } => ExprKind::BinOp {
                left: b(self, left)?,
                op: *op,
                right: b(self, right)?,
            },
            ExprKind::UnaryOp { op, operand } => ExprKind::UnaryOp {
                op: *op,
                operand: b(self, operand)?,
            },
            ExprKind::Compare { left, comparisons } => ExprKind::Compare {
                left: b(self, left)?,
                comparisons: comparisons
                    .iter()
                    .map(|(o, x)| Ok((*o, self.expr(x)?)))
                    .collect::<Result<_, EngineRefusal>>()?,
            },
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => ExprKind::IfExpr {
                test: b(self, test)?,
                body: b(self, body)?,
                else_body: b(self, else_body)?,
            },
            ExprKind::Call {
                func,
                args,
                kwargs,
                optional,
            } => ExprKind::Call {
                func: {
                    // `p.<attr>(...)`: a CALLED attribute of the first parameter (review fold S1/N-2). A
                    // `pandas.Series` attribute / private name keeps its collision refusal (`access` raises it:
                    // only a row has one); any other name is a scalar method of an element (K1) or a row field
                    // (K2), and a field is a value, never a callable -- the role cannot be read, so it is refused
                    if let ExprKind::Attribute { value, .. } = &func.kind {
                        if self.is_row(value)
                            && self.access(func)?.is_some()
                            && !fault("engine_row_call_as_field")
                        {
                            return Err(self.role_undetermined(func));
                        }
                    }
                    b(self, func)?
                },
                args: args
                    .iter()
                    .map(|a| self.expr(a))
                    .collect::<Result<_, _>>()?,
                kwargs: kwargs
                    .iter()
                    .map(|k| {
                        Ok(pyths_syntax::ast::Keyword {
                            value: self.expr(&k.value)?,
                            ..k.clone()
                        })
                    })
                    .collect::<Result<_, EngineRefusal>>()?,
                optional: *optional,
            },
            ExprKind::Subscript {
                value,
                index,
                optional,
            } => ExprKind::Subscript {
                value: b(self, value)?,
                index: b(self, index)?,
                optional: *optional,
            },
            ExprKind::Attribute {
                value,
                attr,
                optional,
            } => ExprKind::Attribute {
                value: b(self, value)?,
                attr: attr.clone(),
                optional: *optional,
            },
            // A.4 A4-E: the forms a STR row kernel reads its fields in (an f-string field, a list / generator
            // comprehension, a tuple / list display, a slice bound). A comprehension variable that spells the row or
            // an alias would re-mean the name inside it, so it is refused (the substitution stays exact).
            ExprKind::FString { parts } => ExprKind::FString {
                parts: parts
                    .iter()
                    .map(|p| match p {
                        pyths_syntax::ast::FStringPart::Expr(x) => {
                            Ok(pyths_syntax::ast::FStringPart::Expr(self.expr(x)?))
                        }
                        lit => Ok(lit.clone()),
                    })
                    .collect::<Result<_, EngineRefusal>>()?,
            },
            ExprKind::ListComp { elt, generators } | ExprKind::GeneratorExp { elt, generators } => {
                let mut gens = Vec::new();
                for g in generators {
                    let mut clash = None;
                    walk::walk_expr(&g.target, &mut |x| {
                        if let ExprKind::Name(n) = &x.kind {
                            if *n == self.row || self.aliases.contains_key(n) {
                                clash = Some(n.clone());
                            }
                        }
                    });
                    if let Some(n) = clash {
                        return Err(self.escape(&format!(
                            "is shadowed by the comprehension variable `{n}` (a row or field name rebound inside a \
                             comprehension)"
                        )));
                    }
                    gens.push(pyths_syntax::ast::Comprehension {
                        target: g.target.clone(),
                        iter: self.expr(&g.iter)?,
                        ifs: g
                            .ifs
                            .iter()
                            .map(|c| self.expr(c))
                            .collect::<Result<_, _>>()?,
                        is_async: g.is_async,
                    });
                }
                let elt = b(self, elt)?;
                if matches!(e.kind, ExprKind::ListComp { .. }) {
                    ExprKind::ListComp {
                        elt,
                        generators: gens,
                    }
                } else {
                    ExprKind::GeneratorExp {
                        elt,
                        generators: gens,
                    }
                }
            }
            ExprKind::List(xs) => {
                ExprKind::List(xs.iter().map(|x| self.expr(x)).collect::<Result<_, _>>()?)
            }
            ExprKind::Tuple(xs) => {
                ExprKind::Tuple(xs.iter().map(|x| self.expr(x)).collect::<Result<_, _>>()?)
            }
            ExprKind::Slice { lower, upper, step } => ExprKind::Slice {
                lower: lower.as_ref().map(|x| b(self, x)).transpose()?,
                upper: upper.as_ref().map(|x| b(self, x)).transpose()?,
                step: step.as_ref().map(|x| b(self, x)).transpose()?,
            },
            // every other form is kept as written; a row mentioned inside it is refused by the closing walk
            _ => return Ok(e.clone()),
        };
        Ok(Expr::new(kind, sp))
    }

    fn opt(&mut self, e: &Option<Expr>) -> Result<Option<Expr>, EngineRefusal> {
        e.as_ref().map(|x| self.expr(x)).transpose()
    }

    fn stmts(&mut self, b: &[Stmt]) -> Result<Vec<Stmt>, EngineRefusal> {
        b.iter().map(|s| self.stmt(s)).collect()
    }

    fn opt_stmts(&mut self, b: &Option<Vec<Stmt>>) -> Result<Option<Vec<Stmt>>, EngineRefusal> {
        b.as_ref().map(|b| self.stmts(b)).transpose()
    }

    /// A store target: a mention of the row (`row["a"] = v`, `row = ...`, `for row in ...`) is refused; an
    /// alias is never a target (it is bound once, by its own removed statement).
    fn target(&mut self, t: &Expr) -> Result<Expr, EngineRefusal> {
        if mentions_name(&[Stmt::new(StmtKind::Expr(t.clone()), t.span)], &self.row) {
            return Err(self.escape("is stored into or rebound"));
        }
        Ok(t.clone())
    }

    fn stmt(&mut self, s: &Stmt) -> Result<Stmt, EngineRefusal> {
        let sp = s.span;
        let k = match &s.kind {
            StmtKind::Expr(e) => StmtKind::Expr(self.expr(e)?),
            StmtKind::Assign { targets, value } => StmtKind::Assign {
                targets: targets
                    .iter()
                    .map(|t| self.target(t))
                    .collect::<Result<_, _>>()?,
                value: self.expr(value)?,
            },
            StmtKind::AugAssign { target, op, value } => StmtKind::AugAssign {
                target: self.target(target)?,
                op: *op,
                value: self.expr(value)?,
            },
            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => StmtKind::AnnAssign {
                target: self.target(target)?,
                annotation: annotation.clone(),
                value: self.opt(value)?,
            },
            StmtKind::Return(v) => StmtKind::Return(self.opt(v)?),
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => StmtKind::If {
                test: self.expr(test)?,
                body: self.stmts(body)?,
                elif_clauses: elif_clauses
                    .iter()
                    .map(|(t, b)| Ok((self.expr(t)?, self.stmts(b)?)))
                    .collect::<Result<_, EngineRefusal>>()?,
                else_body: self.opt_stmts(else_body)?,
            },
            StmtKind::While {
                test,
                body,
                else_body,
            } => StmtKind::While {
                test: self.expr(test)?,
                body: self.stmts(body)?,
                else_body: self.opt_stmts(else_body)?,
            },
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                is_async,
            } => StmtKind::For {
                target: self.target(target)?,
                iter: self.expr(iter)?,
                body: self.stmts(body)?,
                else_body: self.opt_stmts(else_body)?,
                is_async: *is_async,
            },
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                let mut hs = Vec::new();
                for h in handlers {
                    if h.name.as_deref() == Some(self.row.as_str()) {
                        return Err(self.escape("is rebound by `except ... as`"));
                    }
                    let mut h2 = h.clone();
                    h2.exc_type = self.opt(&h.exc_type)?;
                    h2.body = self.stmts(&h.body)?;
                    hs.push(h2);
                }
                StmtKind::Try {
                    body: self.stmts(body)?,
                    handlers: hs,
                    else_body: self.opt_stmts(else_body)?,
                    finally_body: self.opt_stmts(finally_body)?,
                }
            }
            StmtKind::Raise(e, c) => StmtKind::Raise(self.opt(e)?, self.opt(c)?),
            StmtKind::Assert { test, msg } => StmtKind::Assert {
                test: self.expr(test)?,
                msg: self.opt(msg)?,
            },
            // any other statement is kept as written (a row mention inside it is refused by the closing walk)
            _ => return Ok(s.clone()),
        };
        Ok(Stmt::new(k, sp))
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Pos {
    Value,
    Cond,
}

/// One tagged slot of the specialised target: its value variable, its scalar, its hidden kind parameter and
/// how a refusal names it (K1: the parameter; K2: `row["a"]`).
struct SlotVar {
    name: String,
    scalar: Scalar,
    kind: String,
    display: String,
}

/// Does `body` read an attribute of the name `math` (`math.sqrt(...)`, `math.pi`)?
fn reads_math_attribute(body: &[Stmt]) -> bool {
    let mut found = false;
    walk::walk_body_exprs(body, &mut |e| {
        if let ExprKind::Attribute { value, .. } = &e.kind {
            found |= matches!(&value.kind, ExprKind::Name(m) if m == "math");
        }
    });
    found
}

/// The slot desugarer (closed world): every admitted use of a slot name is rewritten into scalar code
/// over (value, kind) and the engine helpers; every other use is refused naming the slot. K1 has at most one
/// slot (lane 0); a K2 kernel has one per slot field (spine M4).
struct Rw<'a> {
    slots: Vec<SlotVar>,
    ret: Lane,
    user_defs: &'a BTreeSet<String>,
    span: Span,
    /// A.4 A4-E: `Some(params)` in a str plan -- `<name> is None` folds only for these names ([`Rw::foldable`]).
    fold: Option<BTreeSet<String>>,
}

impl Rw<'_> {
    fn slot_of(&self, e: &Expr) -> Option<&SlotVar> {
        match &e.kind {
            ExprKind::Name(n) => self.slots.iter().find(|s| s.name == *n),
            _ => None,
        }
    }

    fn is_slot(&self, e: &Expr) -> bool {
        self.slot_of(e).is_some()
    }

    fn is_slot_name(&self, n: &str) -> bool {
        self.slots.iter().any(|s| s.name == n)
    }

    fn expr_mentions_slot(&self, e: &Expr) -> bool {
        if self.slots.is_empty() {
            return false;
        }
        let mut hit = false;
        walk::walk_expr(e, &mut |x| {
            if matches!(&x.kind, ExprKind::Name(n) if self.is_slot_name(n)) {
                hit = true;
            }
            if let ExprKind::Lambda { params, .. } = &x.kind {
                if params.iter().any(|p| self.is_slot_name(&p.name)) {
                    hit = true;
                }
            }
        });
        hit
    }

    fn stmt_mentions_slot(&self, st: &Stmt) -> bool {
        if self.slots.is_empty() {
            return false;
        }
        let mut hit = false;
        walk::walk_stmts(std::slice::from_ref(st), &mut |x| {
            walk::for_each_stmt_expr(x, &mut |e| hit |= self.expr_mentions_slot(e));
            match &x.kind {
                StmtKind::Try { handlers, .. } => {
                    hit |= handlers
                        .iter()
                        .any(|h| h.name.as_deref().is_some_and(|n| self.is_slot_name(n)));
                }
                StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
                    hit |= self.is_slot_name(name)
                }
                StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => {
                    hit |= ns.iter().any(|n| self.is_slot_name(n))
                }
                _ => {}
            }
        });
        hit
    }

    fn not_modelled(&self, what: &str) -> EngineRefusal {
        let names: Vec<&str> = self.slots.iter().map(|s| s.display.as_str()).collect();
        let s = &self.slots[0];
        let (n, scalar) = if names.len() == 1 {
            (names[0].to_string(), s.scalar.name().to_string())
        } else {
            (
                names.join("` / `"),
                "a value of its column's type".to_string(),
            )
        };
        refuse(
            R_BINDING,
            format!(
                "the parameter `{n}` is observed as `{scalar}` or a missing value (typed from the column, never \
                 the annotation); {what} is not modelled for a missing value on the engine path (admitted: \
                 `{n} is None` / `is not None`, `{n} == c` / `!= c` with a simple `c`, a truth test, an \
                 arithmetic / ordering operand, `float({n})` / `int({n})` / `abs({n})`, an argument of `round` / `min` / `max` or of an \
                 admitted `math` function, `return {n}`)"
            ),
        )
    }

    fn call(&self, name: &str, args: Vec<Expr>) -> Expr {
        Expr::new(
            ExprKind::Call {
                func: Box::new(Expr::name(name, self.span)),
                args,
                kwargs: Vec::new(),
                optional: false,
            },
            self.span,
        )
    }

    fn kind_of(&self, x: &Expr) -> Expr {
        let s = self.slot_of(x).expect("a slot");
        Expr::name(&s.kind, self.span)
    }

    fn helper(&self, base: &str, x: &Expr) -> Expr {
        let s = self.slot_of(x).expect("slot");
        self.call(
            &engine_name(
                NameClass::Helper,
                format_args!("{base}_{}", s.scalar.name()),
            ),
            vec![x.clone(), Expr::name(&s.kind, self.span)],
        )
    }

    fn cmp(&self, left: Expr, op: BinOp, right: Expr) -> Expr {
        Expr::new(
            ExprKind::Compare {
                left: Box::new(left),
                comparisons: vec![(op, right)],
            },
            self.span,
        )
    }

    fn logic(&self, left: Expr, op: BinOp, right: Expr) -> Expr {
        Expr::new(
            ExprKind::BinOp {
                left: Box::new(left),
                op,
                right: Box::new(right),
            },
            self.span,
        )
    }

    /// A `return` of `None` (bare, `return None`, or the fall-through).
    fn none_return(&self, span: Span) -> Stmt {
        let r = self.ret.scalar.name();
        if self.ret.scalar == Scalar::Str {
            // A.4 A4-E: `str | None` returns A4-R's OptStr `None` (address 0, validity 0 in the batch entry); a plain
            // `str` return of None is unrepresentable (refused 3 at the row)
            let v = if self.ret.slot == Slot::None {
                Expr::new(ExprKind::NoneLiteral, span)
            } else {
                self.call(&engine_name(NameClass::Helper, "str_noneplain"), vec![])
            };
            return Stmt::new(StmtKind::Return(Some(v)), span);
        }
        let call = if self.ret.slot == Slot::None {
            self.call(
                &engine_name(NameClass::Helper, format_args!("none_ret_{r}")),
                vec![],
            )
        } else {
            self.call(
                &engine_name(NameClass::Helper, format_args!("noneplain_{r}")),
                vec![],
            )
        };
        Stmt::new(StmtKind::Return(Some(call)), span)
    }

    /// CPython evaluates EVERY argument of a call (both operands of `**`) before the callee validates them, so an
    /// exception raised by a later argument wins over the `TypeError` of a `None` slot (and over the refusal of a
    /// `pd.NA` one). The slot's check (`__pyths_val_<T>`) runs where the slot is evaluated, which is CPython's order
    /// exactly when no LATER sibling can raise. A slot followed by a sibling that can raise (anything but a name, a
    /// literal or a `math` constant) is refused, never lowered in the wrong order.
    fn slot_before_raising_sibling(&self, args: &[Expr]) -> Result<(), EngineRefusal> {
        if order_check_dropped() {
            return Ok(()); // the paired control: the immediate check, whatever follows the slot
        }
        let Some(first) = args.iter().position(|a| self.is_slot(a)) else {
            return Ok(());
        };
        if args[first + 1..].iter().any(|a| !Self::cannot_raise(a)) {
            return Err(self.not_modelled(
                "passing it as an argument that is followed by an argument that can raise (CPython evaluates                  every argument before the call checks a missing value, so the later argument's exception wins;                  bind that argument to a local first)",
            ));
        }
        Ok(())
    }

    /// An expression whose evaluation cannot raise: a name, a literal, a negated number literal, a `math` constant.
    fn cannot_raise(e: &Expr) -> bool {
        match &e.kind {
            ExprKind::Name(_)
            | ExprKind::IntLiteral(_)
            | ExprKind::FloatLiteral(_)
            | ExprKind::BoolLiteral(_)
            | ExprKind::NoneLiteral
            | ExprKind::StringLiteral(_) => true,
            ExprKind::UnaryOp {
                op: UnaryOp::Neg | UnaryOp::Pos,
                operand,
            } => matches!(
                operand.kind,
                ExprKind::IntLiteral(_) | ExprKind::FloatLiteral(_)
            ),
            ExprKind::Attribute { value, attr, .. } => {
                matches!(&value.kind, ExprKind::Name(m) if m == "math")
                    && matches!(attr.as_str(), "pi" | "e" | "tau" | "inf" | "nan")
            }
            _ => false,
        }
    }

    fn operand(&self, e: &Expr) -> Result<Expr, EngineRefusal> {
        if self.is_slot(e) {
            Ok(self.helper("val", e))
        } else {
            self.expr(e, Pos::Value)
        }
    }

    /// A side-effect-free operand that is never `None`: a non-slot name or a number / bool literal.
    fn simple_non_none(&self, e: &Expr) -> bool {
        match &e.kind {
            ExprKind::Name(n) => !self.is_slot_name(n) && n != "None",
            ExprKind::IntLiteral(_) | ExprKind::FloatLiteral(_) | ExprKind::BoolLiteral(_) => true,
            ExprKind::UnaryOp {
                op: UnaryOp::Neg,
                operand,
            } => matches!(
                operand.kind,
                ExprKind::IntLiteral(_) | ExprKind::FloatLiteral(_)
            ),
            _ => false,
        }
    }

    /// `math.isnan(<one arg>)` where `math` is not a user binding: lowered natively (`v != v`), the engine
    /// imports no `math` (R-A3-1).
    fn math_isnan(&self, func: &Expr, args: &[Expr]) -> bool {
        args.len() == 1
            && matches!(&func.kind, ExprKind::Attribute { value, attr, .. }
                if attr == "isnan" && matches!(&value.kind, ExprKind::Name(m) if m == "math" && !self.user_defs.contains(m)))
    }

    fn is_none_lit(e: &Expr) -> bool {
        matches!(e.kind, ExprKind::NoneLiteral)
    }

    /// May `<e> is None` fold to a constant? M3 (numeric plan, `fold` None): every non-slot name (an int / float
    /// / bool is never None). A4-E (str plan): a literal or a PARAMETER of the specialised target only.
    fn foldable(&self, e: &Expr) -> bool {
        match (&self.fold, &e.kind) {
            (None, _) => true,
            (Some(ps), ExprKind::Name(n)) => ps.contains(n),
            (Some(_), _) => true,
        }
    }

    fn is_test(&self, left: &Expr, op: BinOp, right: &Expr) -> Result<Expr, EngineRefusal> {
        let negate = op == BinOp::IsNot;
        let (l_none, r_none) = (Self::is_none_lit(left), Self::is_none_lit(right));
        let other = if r_none {
            left
        } else if l_none {
            right
        } else {
            return Err(refuse(
                R_OP,
                "`is` / `is not` is modelled on the engine path only against `None`",
            ));
        };
        if l_none && r_none {
            return Ok(Expr::bool_lit(!negate, self.span));
        }
        if self.is_slot(other) {
            let (o, one) = (
                if negate { BinOp::NotEq } else { BinOp::Eq },
                Expr::int(1, self.span),
            );
            return Ok(self.cmp(self.kind_of(other), o, one));
        }
        if self.simple_non_none(other) && self.foldable(other) {
            // CPython: an int / float / bool object (every non-slot value of an engine kernel) is never None
            return Ok(Expr::bool_lit(negate, self.span));
        }
        if self.fold.is_some() {
            // A.4 A4-E: a str plan's local may be a `str | None`; its `is None` is the typed checker's (A4-O OQ-A)
            return Ok(self.cmp(left.clone(), op, right.clone()));
        }
        Err(refuse(
            R_OP,
            "`<expr> is None` is modelled on the engine path only for a name or a literal (the operand could \
             have effects or be a void call's None)",
        ))
    }

    fn eq_test(&self, left: &Expr, op: BinOp, right: &Expr) -> Result<Expr, EngineRefusal> {
        let (x, other) = if self.is_slot(left) {
            (left, right)
        } else {
            (right, left)
        };
        let one = || Expr::int(1, self.span);
        let zero = || Expr::int(0, self.span);
        if let (Some(a), Some(b)) = (self.slot_of(x), self.slot_of(other)) {
            if a.name == b.name {
                // `x == x` / `x != x` (the NaN probe): CPython `None == None` is True, `pd.NA == pd.NA` is NA
                // (refused); the guard returns the kind, so kind 1 decides without reading the value
                let guard = self.call(
                    &engine_name(NameClass::Helper, "naguard"),
                    vec![self.kind_of(x)],
                );
                let value_cmp = self.cmp(x.clone(), op, other.clone());
                return Ok(if op == BinOp::Eq {
                    self.logic(self.cmp(guard, BinOp::Eq, one()), BinOp::Or, value_cmp)
                } else {
                    self.logic(self.cmp(guard, BinOp::NotEq, one()), BinOp::And, value_cmp)
                });
            }
            // spine M4: two DIFFERENT slots (`row["a"] == row["b"]`). BOTH kinds are guarded before either value
            // is read (a pd.NA on either side is NA in CPython: refused, D-3), then CPython's NoneType rule:
            // `None == None` is True, `None == v` is False, two values compare by value.
            let (ka, kb) = (self.kind_of(x), self.kind_of(other));
            let left_guard =
                self.call(&engine_name(NameClass::Helper, "naguard"), vec![ka.clone()]);
            let right_guard = if fault("engine_two_slot_left_only") {
                kb.clone()
            } else {
                self.call(&engine_name(NameClass::Helper, "naguard"), vec![kb.clone()])
            };
            // the sum is >= 0 whatever the kinds: the conjunct exists only to evaluate both guards first
            let guards = self.cmp(
                self.logic(left_guard, BinOp::Add, right_guard),
                BinOp::GtEq,
                zero(),
            );
            let both_none = self.logic(
                self.cmp(ka.clone(), BinOp::Eq, one()),
                BinOp::And,
                self.cmp(kb.clone(), BinOp::Eq, one()),
            );
            let both_values = self.logic(
                self.logic(
                    self.cmp(ka, BinOp::Eq, zero()),
                    BinOp::And,
                    self.cmp(kb, BinOp::Eq, zero()),
                ),
                BinOp::And,
                self.cmp(left.clone(), BinOp::Eq, right.clone()),
            );
            let equal = self.logic(both_none, BinOp::Or, both_values);
            let equal = if op == BinOp::Eq {
                equal
            } else {
                Expr::new(
                    ExprKind::UnaryOp {
                        op: UnaryOp::Not,
                        operand: Box::new(equal),
                    },
                    self.span,
                )
            };
            return Ok(self.logic(guards, BinOp::And, equal));
        }
        if Self::is_none_lit(other) {
            return Err(self.not_modelled("`== None` / `!= None` (write `is None`)"));
        }
        if !self.simple_non_none(other) {
            return Err(self.not_modelled("`==` / `!=` against a non-simple operand"));
        }
        // CPython: `None == c` is False, `None != c` is True; `pd.NA == c` is NA (refused, D-3). The
        // guard runs first (a NA refuses), then the value compare only when the slot holds a value.
        let guard = self.call(
            &engine_name(NameClass::Helper, "naguard"),
            vec![self.kind_of(x)],
        );
        let value_cmp = if std::ptr::eq(x, left) {
            self.cmp(x.clone(), op, other.clone())
        } else {
            self.cmp(other.clone(), op, x.clone())
        };
        Ok(if op == BinOp::Eq {
            self.logic(self.cmp(guard, BinOp::Eq, zero()), BinOp::And, value_cmp)
        } else {
            self.logic(self.cmp(guard, BinOp::NotEq, zero()), BinOp::Or, value_cmp)
        })
    }

    fn expr(&self, e: &Expr, pos: Pos) -> Result<Expr, EngineRefusal> {
        if self.slots.is_empty() {
            return self.expr_no_slot(e);
        }
        let sp = e.span;
        Ok(match &e.kind {
            ExprKind::Name(_) if self.is_slot(e) => {
                if pos == Pos::Cond {
                    self.helper("truth", e)
                } else {
                    return Err(self.not_modelled(
                        "a use as a plain value (a binding, an argument, a container)",
                    ));
                }
            }
            ExprKind::Compare { left, comparisons } => {
                if comparisons.len() == 1 {
                    let (op, right) = &comparisons[0];
                    if matches!(op, BinOp::Is | BinOp::IsNot) {
                        return self.is_test(left, *op, right);
                    }
                    if matches!(op, BinOp::Eq | BinOp::NotEq)
                        && (self.is_slot(left) || self.is_slot(right))
                    {
                        return self.eq_test(left, *op, right);
                    }
                }
                let mut prev_slot = self.is_slot(left);
                let left2 = self.operand(left)?;
                let mut out = Vec::new();
                for (op, r) in comparisons {
                    if matches!(op, BinOp::Is | BinOp::IsNot) {
                        return Err(refuse(R_OP, "`is` / `is not` inside a comparison chain is not modelled on the engine path"));
                    }
                    let rs = self.is_slot(r);
                    if matches!(op, BinOp::Eq | BinOp::NotEq | BinOp::In | BinOp::NotIn)
                        && (prev_slot || rs)
                    {
                        return Err(
                            self.not_modelled("an `==` / `!=` / `in` link of a comparison chain")
                        );
                    }
                    out.push((*op, self.operand(r)?));
                    prev_slot = rs;
                }
                Expr::new(
                    ExprKind::Compare {
                        left: Box::new(left2),
                        comparisons: out,
                    },
                    sp,
                )
            }
            ExprKind::BinOp { left, op, right } => match op {
                BinOp::And | BinOp::Or => {
                    let p = if pos == Pos::Cond {
                        Pos::Cond
                    } else {
                        Pos::Value
                    };
                    Expr::new(
                        ExprKind::BinOp {
                            left: Box::new(self.expr(left, p)?),
                            op: *op,
                            right: Box::new(self.expr(right, p)?),
                        },
                        sp,
                    )
                }
                BinOp::In
                | BinOp::NotIn
                | BinOp::Is
                | BinOp::IsNot
                | BinOp::NullishCoalesce
                | BinOp::Pipeline => {
                    if self.expr_mentions_slot(e) {
                        return Err(self.not_modelled("this operator"));
                    }
                    e.clone()
                }
                _ => {
                    if *op == BinOp::Pow {
                        // `float_pow` / `long_pow` convert their operands after both are evaluated
                        self.slot_before_raising_sibling(&[(**left).clone(), (**right).clone()])?;
                    }
                    Expr::new(
                        ExprKind::BinOp {
                            left: Box::new(self.operand(left)?),
                            op: *op,
                            right: Box::new(self.operand(right)?),
                        },
                        sp,
                    )
                }
            },
            ExprKind::UnaryOp { op, operand } => Expr::new(
                ExprKind::UnaryOp {
                    op: *op,
                    operand: Box::new(if *op == UnaryOp::Not {
                        self.expr(operand, Pos::Cond)?
                    } else {
                        self.operand(operand)?
                    }),
                },
                sp,
            ),
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => Expr::new(
                ExprKind::IfExpr {
                    test: Box::new(self.expr(test, Pos::Cond)?),
                    body: Box::new(self.expr(body, pos)?),
                    else_body: Box::new(self.expr(else_body, pos)?),
                },
                sp,
            ),
            ExprKind::Call { func, args, .. } if self.math_isnan(func, args) => {
                if self.is_slot(&args[0]) {
                    self.helper("isnan", &args[0])
                } else if self.simple_non_none(&args[0]) {
                    self.cmp(args[0].clone(), BinOp::NotEq, args[0].clone())
                } else {
                    return Err(refuse(R_OP, ISNAN_SIMPLE));
                }
            }
            ExprKind::Call {
                func,
                args,
                kwargs,
                optional,
            } => {
                if self.expr_mentions_slot(func) {
                    return Err(self.not_modelled("a call through the parameter"));
                }
                let builtin = match &func.kind {
                    ExprKind::Name(n) if !self.user_defs.contains(n) => Some(n.as_str()),
                    _ => None,
                };
                // the maths calls take the slot's VALUE: a `None` raises TypeError (as every one of them does in
                // CPython), a `pd.NA` is the na-operation refusal (D-3)
                // (which `math` functions: the ones with a row in the operation table, the ONE list of them)
                let maths = matches!(builtin, Some("min" | "max" | "round"))
                    || (builtin == Some("pow") && args.len() == 2)
                    || matches!(&func.kind, ExprKind::Attribute { value, attr, .. }
                        if matches!(&value.kind, ExprKind::Name(m) if m == "math" && !self.user_defs.contains(m))
                            && crate::engine_ops::has_op(&format!("math.{attr}")));
                if maths {
                    self.slot_before_raising_sibling(args)?;
                }
                let mut out = Vec::new();
                for a in args {
                    if self.is_slot(a) {
                        match builtin {
                            // CPython: float(None) / int(None) / float(pd.NA) / int(pd.NA) raise TypeError
                            Some("float") | Some("int") if args.len() == 1 => {
                                out.push(self.helper("conv", a))
                            }
                            // abs(None) raises TypeError; abs(pd.NA) is NA (refused, D-3)
                            Some("abs") if args.len() == 1 => out.push(self.helper("val", a)),
                            _ if maths => out.push(self.helper("val", a)),
                            _ => return Err(self.not_modelled("passing it as a call argument")),
                        }
                    } else {
                        out.push(self.expr(a, Pos::Value)?);
                    }
                }
                if kwargs.iter().any(|k| self.expr_mentions_slot(&k.value)) {
                    return Err(self.not_modelled("passing it as a keyword argument"));
                }
                Expr::new(
                    ExprKind::Call {
                        func: func.clone(),
                        args: out,
                        kwargs: kwargs.clone(),
                        optional: *optional,
                    },
                    sp,
                )
            }
            ExprKind::Subscript {
                value,
                index,
                optional,
            } => {
                if self.expr_mentions_slot(value) {
                    return Err(self.not_modelled("subscripting it"));
                }
                Expr::new(
                    ExprKind::Subscript {
                        value: value.clone(),
                        index: Box::new(self.operand(index)?),
                        optional: *optional,
                    },
                    sp,
                )
            }
            // E2.2 control (c): the slot rule dropped for a format field -- the slot's value lane is formatted with no
            // missing-value test (a missing row's text is the lane's placeholder value, never CPython's `None`)
            ExprKind::FString { .. } if fault("engine_slot_format_admitted") => e.clone(),
            _ => {
                if self.expr_mentions_slot(e) {
                    return Err(self.not_modelled("this expression form (an attribute, a container, a comprehension, a lambda, an f-string)"));
                }
                e.clone()
            }
        })
    }

    /// No slot: only the `is None` folding (`x is None` on a K1 scalar is False in CPython).
    fn expr_no_slot(&self, e: &Expr) -> Result<Expr, EngineRefusal> {
        let mut err = None;
        let out = map_expr(e, &mut |x| {
            if let ExprKind::Call { func, args, .. } = &x.kind {
                if self.math_isnan(func, args) {
                    if self.simple_non_none(&args[0]) {
                        return Some(self.cmp(args[0].clone(), BinOp::NotEq, args[0].clone()));
                    }
                    err.get_or_insert(refuse(R_OP, ISNAN_SIMPLE));
                    return None;
                }
            }
            if let ExprKind::Compare { left, comparisons } = &x.kind {
                if comparisons
                    .iter()
                    .any(|(op, _)| matches!(op, BinOp::Is | BinOp::IsNot))
                {
                    if comparisons.len() != 1 {
                        err.get_or_insert(refuse(R_OP, "`is` / `is not` inside a comparison chain is not modelled on the engine path"));
                        return None;
                    }
                    match self.is_test(left, comparisons[0].0, &comparisons[0].1) {
                        Ok(v) => return Some(v),
                        Err(e) => {
                            err.get_or_insert(e);
                            return None;
                        }
                    }
                }
            }
            None
        });
        match err {
            Some(e) => Err(e),
            None => Ok(out),
        }
    }

    fn stmts(&self, b: &[Stmt]) -> Result<Vec<Stmt>, EngineRefusal> {
        b.iter().map(|s| self.stmt(s)).collect()
    }

    fn opt_stmts(&self, b: &Option<Vec<Stmt>>) -> Result<Option<Vec<Stmt>>, EngineRefusal> {
        b.as_ref().map(|b| self.stmts(b)).transpose()
    }

    fn target_check(&self, t: &Expr) -> Result<(), EngineRefusal> {
        if self.expr_mentions_slot(t) {
            return Err(self.not_modelled("rebinding it"));
        }
        Ok(())
    }

    fn stmt(&self, s: &Stmt) -> Result<Stmt, EngineRefusal> {
        let sp = s.span;
        let k = match &s.kind {
            StmtKind::Expr(e) => StmtKind::Expr(self.expr(e, Pos::Value)?),
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    self.target_check(t)?;
                }
                StmtKind::Assign {
                    targets: targets.clone(),
                    value: self.expr(value, Pos::Value)?,
                }
            }
            StmtKind::AugAssign { target, op, value } => {
                self.target_check(target)?;
                StmtKind::AugAssign {
                    target: target.clone(),
                    op: *op,
                    value: self.expr(value, Pos::Value)?,
                }
            }
            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => {
                self.target_check(target)?;
                StmtKind::AnnAssign {
                    target: target.clone(),
                    annotation: annotation.clone(),
                    value: value
                        .as_ref()
                        .map(|v| self.expr(v, Pos::Value))
                        .transpose()?,
                }
            }
            StmtKind::Return(v) => match v {
                None => return Ok(self.none_return(sp)),
                Some(e) if Self::is_none_lit(e) => return Ok(self.none_return(sp)),
                // `return a if c else b` with a `None` / slot arm: one `return` per arm (only one arm is
                // evaluated in CPython too), so each arm takes the `return None` / `return <slot>` rule
                Some(e)
                    if matches!(&e.kind, ExprKind::IfExpr { body, else_body, .. }
                    if [body, else_body].iter().any(|a| Self::is_none_lit(a) || self.is_slot(a)
                        || matches!(a.kind, ExprKind::IfExpr { .. }))) =>
                {
                    let ExprKind::IfExpr {
                        test,
                        body,
                        else_body,
                    } = &e.kind
                    else {
                        unreachable!()
                    };
                    let arm = |x: &Expr| Stmt::new(StmtKind::Return(Some(x.clone())), sp);
                    let as_if = Stmt::new(
                        StmtKind::If {
                            test: (**test).clone(),
                            body: vec![arm(body)],
                            elif_clauses: Vec::new(),
                            else_body: Some(vec![arm(else_body)]),
                        },
                        sp,
                    );
                    return self.stmt(&as_if);
                }
                Some(e) if self.is_slot(e) => {
                    let base = if self.ret.slot == Slot::None {
                        "ret"
                    } else {
                        "retplain"
                    };
                    StmtKind::Return(Some(self.helper(base, e)))
                }
                Some(e) => StmtKind::Return(Some(self.expr(e, Pos::Value)?)),
            },
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => StmtKind::If {
                test: self.expr(test, Pos::Cond)?,
                body: self.stmts(body)?,
                elif_clauses: elif_clauses
                    .iter()
                    .map(|(t, b)| Ok((self.expr(t, Pos::Cond)?, self.stmts(b)?)))
                    .collect::<Result<_, EngineRefusal>>()?,
                else_body: self.opt_stmts(else_body)?,
            },
            StmtKind::While {
                test,
                body,
                else_body,
            } => StmtKind::While {
                test: self.expr(test, Pos::Cond)?,
                body: self.stmts(body)?,
                else_body: self.opt_stmts(else_body)?,
            },
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                is_async,
            } => {
                self.target_check(target)?;
                StmtKind::For {
                    target: target.clone(),
                    iter: self.expr(iter, Pos::Value)?,
                    body: self.stmts(body)?,
                    else_body: self.opt_stmts(else_body)?,
                    is_async: *is_async,
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                let mut hs = Vec::new();
                for h in handlers {
                    if h.name.as_deref().is_some_and(|n| self.is_slot_name(n)) {
                        return Err(self.not_modelled("rebinding it in `except ... as`"));
                    }
                    if h.exc_type
                        .as_ref()
                        .is_some_and(|t| self.expr_mentions_slot(t))
                    {
                        return Err(self.not_modelled("an `except` clause naming it"));
                    }
                    let mut h2 = h.clone();
                    h2.body = self.stmts(&h.body)?;
                    hs.push(h2);
                }
                StmtKind::Try {
                    body: self.stmts(body)?,
                    handlers: hs,
                    else_body: self.opt_stmts(else_body)?,
                    finally_body: self.opt_stmts(finally_body)?,
                }
            }
            StmtKind::Raise(e, c) => StmtKind::Raise(
                e.as_ref().map(|e| self.expr(e, Pos::Value)).transpose()?,
                c.as_ref().map(|c| self.expr(c, Pos::Value)).transpose()?,
            ),
            StmtKind::Assert { test, msg } => StmtKind::Assert {
                test: self.expr(test, Pos::Cond)?,
                msg: msg.as_ref().map(|m| self.expr(m, Pos::Value)).transpose()?,
            },
            StmtKind::Break | StmtKind::Continue | StmtKind::Pass => s.kind.clone(),
            _ => {
                if self.stmt_mentions_slot(s) {
                    return Err(self.not_modelled("this statement"));
                }
                // no slot use: still fold `is None` inside the expressions the analysis may admit
                return Ok(s.clone());
            }
        };
        Ok(Stmt::new(k, sp))
    }
}

/// Rebuild `e` bottom-up, letting `f` replace a node (pre-order: a replaced node is not descended).
fn map_expr(e: &Expr, f: &mut dyn FnMut(&Expr) -> Option<Expr>) -> Expr {
    if let Some(r) = f(e) {
        return r;
    }
    let sp = e.span;
    let b = |x: &Expr, f: &mut dyn FnMut(&Expr) -> Option<Expr>| Box::new(map_expr(x, f));
    let kind = match &e.kind {
        ExprKind::BinOp { left, op, right } => ExprKind::BinOp {
            left: b(left, f),
            op: *op,
            right: b(right, f),
        },
        ExprKind::UnaryOp { op, operand } => ExprKind::UnaryOp {
            op: *op,
            operand: b(operand, f),
        },
        ExprKind::Compare { left, comparisons } => ExprKind::Compare {
            left: b(left, f),
            comparisons: comparisons
                .iter()
                .map(|(o, x)| (*o, map_expr(x, f)))
                .collect(),
        },
        ExprKind::IfExpr {
            test,
            body,
            else_body,
        } => ExprKind::IfExpr {
            test: b(test, f),
            body: b(body, f),
            else_body: b(else_body, f),
        },
        ExprKind::Call {
            func,
            args,
            kwargs,
            optional,
        } => ExprKind::Call {
            func: func.clone(),
            args: args.iter().map(|a| map_expr(a, f)).collect(),
            kwargs: kwargs.clone(),
            optional: *optional,
        },
        ExprKind::Subscript {
            value,
            index,
            optional,
        } => ExprKind::Subscript {
            value: b(value, f),
            index: b(index, f),
            optional: *optional,
        },
        _ => return e.clone(),
    };
    Expr::new(kind, sp)
}

// ------------------------------------------------------------------------------- the batch entry
/// The module facts the batch entry needs (indices into the engine module).
#[derive(Clone, Debug)]
pub(crate) struct BatchLayout {
    pub target_idx: u32,
    pub alloc_idx: u32,
    /// global 0 (`__heap_ptr`)
    pub heap_global: u32,
    /// `__err_code`, read and reset only when `has_err_code`
    pub err_code: u32,
    pub has_err_code: bool,
    /// `__err_msg`, read and reset only when `has_err_msg`
    pub err_msg: u32,
    pub has_err_msg: bool,
    pub ovf: u32,
    pub refuse: u32,
    pub none_ret: u32,
    /// A.4 A4-E: `__strFinish` (a str plan only; the ONE header writer, R-A4-2).
    pub str_finish: Option<u32>,
}

fn mem(offset: u32, align: u32) -> MemArg {
    MemArg {
        offset: offset as u64,
        align,
        memory_index: 0,
    }
}

/// `engine_wrong_kernel` (V-A1-2): every `<e> + 1` in a `return` value (at any `if` depth) becomes `<e> + 2`.
/// The rewrite runs on the user's body before every slot / projection rewrite reads it.
#[cfg(feature = "test-faults")]
fn wrong_kernel(body: Vec<Stmt>) -> Vec<Stmt> {
    fn plus_two(e: &Expr) -> Expr {
        map_expr(e, &mut |x| match &x.kind {
            ExprKind::BinOp {
                left,
                op: BinOp::Add,
                right,
            } if matches!(right.kind, ExprKind::IntLiteral(1)) => Some(Expr::new(
                ExprKind::BinOp {
                    left: Box::new(plus_two(left)),
                    op: BinOp::Add,
                    right: Box::new(Expr::new(ExprKind::IntLiteral(2), right.span)),
                },
                x.span,
            )),
            _ => None,
        })
    }
    fn stmts(b: Vec<Stmt>) -> Vec<Stmt> {
        b.into_iter()
            .map(|s| {
                let kind = match s.kind {
                    StmtKind::Return(Some(e)) => StmtKind::Return(Some(plus_two(&e))),
                    StmtKind::If {
                        test,
                        body,
                        elif_clauses,
                        else_body,
                    } => StmtKind::If {
                        test,
                        body: stmts(body),
                        elif_clauses: elif_clauses
                            .into_iter()
                            .map(|(t, b)| (t, stmts(b)))
                            .collect(),
                        else_body: else_body.map(stmts),
                    },
                    k => k,
                };
                Stmt::new(kind, s.span)
            })
            .collect()
    }
    stmts(body)
}

/// Test-faults builds only: the engine mutants of the batch entry (paired controls of the M3 exit).
#[cfg(feature = "test-faults")]
fn fault(name: &str) -> bool {
    crate::test_faults::active().as_deref() == Some(name)
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn fault(_name: &str) -> bool {
    false
}

/// `Rw::slot_before_raising_sibling` skipped: a `None` slot's check runs at its argument position whatever
/// follows it (the paired control of the argument-order check).
fn order_check_dropped() -> bool {
    fault("engine_slot_order_check_dropped")
}

/// The `__pyths_batch_<fn>` function body (`(i32 in_ptr, i32 out_ptr) -> i32`) over `plan.columns.len()`
/// wire columns (K1: one; K2: one per projected field, spine M4) and the constants.
pub(crate) fn batch_entry(plan: &EnginePlan, l: &BatchLayout) -> crate::emit::Function {
    // locals (params 0 = in, 1 = out)
    const IN: u32 = 0;
    const OUT: u32 = 1;
    const N: u32 = 2;
    const ROW: u32 = 3;
    const RDATA: u32 = 4;
    const RVALID: u32 = 5;
    const NULLC: u32 = 6;
    const TMP: u32 = 7;
    const RBYTES: u32 = 8;
    const VBYTES: u32 = 9;
    const RES32: u32 = 10; // i32 result (bool)
    const IDX: u32 = 11; // i32 scratch (a DICT code)
    const RESI: u32 = 12; // i64
    const VI: u32 = 13; // i64 scratch (a bool constant's slot)
    const RESF: u32 = 14; // f64
                          // per column c: 10 i32 (TAG MK VPTR DPTR BIT VTAG VDPTR DVPTR DLEN POS), then one i64 KIND each, then one
                          // value local each (the lane's type), then the constants
    const PER_COL_I32: u32 = 10;
    let ncols = plan.columns.len() as u32;
    let n_consts = plan.consts.len() as u32;
    let k2 = plan.kernel == Kernel::K2;
    let col_base: u32 = 15;
    let c_i32 = |c: u32, k: u32| col_base + c * PER_COL_I32 + k;
    let (tag_l, mk_l, vptr_l, dptr_l, bit_l, vtag_l, vdptr_l, dvptr_l, dlen_l, pos_l) = (
        |c: u32| c_i32(c, 0),
        |c: u32| c_i32(c, 1),
        |c: u32| c_i32(c, 2),
        |c: u32| c_i32(c, 3),
        |c: u32| c_i32(c, 4),
        |c: u32| c_i32(c, 5),
        |c: u32| c_i32(c, 6),
        |c: u32| c_i32(c, 7),
        |c: u32| c_i32(c, 8),
        |c: u32| c_i32(c, 9),
    );
    let kind_base = col_base + ncols * PER_COL_I32;
    let kind_l = |c: u32| kind_base + c;
    let val_base = kind_base + ncols;
    let val_l = |c: u32| val_base + c;
    let const_base = val_base + ncols;
    let mut locals: Vec<(u32, ValType)> = vec![
        (10, ValType::I32),
        (2, ValType::I64),
        (1, ValType::F64),
        (ncols * PER_COL_I32, ValType::I32),
        (ncols, ValType::I64),
    ];
    for lane in &plan.columns {
        locals.push((1, lane.scalar.val_type()));
    }
    for lane in &plan.consts {
        locals.push((1, lane.scalar.val_type()));
    }
    // A.4 A4-E (E-6 / E-7): a str plan's locals, after every M3 local (a numeric plan's locals are unchanged):
    // MARK = the end of the committed result bytes (the per-row heap mark), D0 = their start, SPTR / SLEN = the
    // row result's bytes, HWM / LWM = the test-only per-row working-memory high / low water (V-A4-13).
    let has_str = plan.str_machinery();
    let str_base = const_base + n_consts;
    let (mark_l, d0_l, sptr_l, slen_l, hwm_l, lwm_l) = (
        str_base,
        str_base + 1,
        str_base + 2,
        str_base + 3,
        str_base + 4,
        str_base + 5,
    );
    if has_str {
        locals.push((6, ValType::I32));
    }
    let row_stats = has_str && fault("engine_str_row_stats");
    let str_ret = plan.ret.scalar == Scalar::Str;
    let finish = |f: &mut crate::emit::Function| {
        f.instruction(&I::Call(
            l.str_finish
                .expect("a str plan's module emits `__strFinish` (has_str)"),
        ));
    };
    let mut f = crate::emit::Function::new(locals);
    let ret = plan.ret;

    // `fail(status, code)`: write the status + code and return the status (from inside any block).
    let fail = |f: &mut crate::emit::Function, status: u32, code: u32| {
        f.instruction(&I::LocalGet(OUT));
        f.instruction(&I::I32Const(status as i32));
        f.instruction(&I::I32Store(mem(abi::OUT_STATUS, 2)));
        f.instruction(&I::LocalGet(OUT));
        f.instruction(&I::I32Const(code as i32));
        f.instruction(&I::I32Store(mem(abi::OUT_CODE, 2)));
        f.instruction(&I::I32Const(status as i32));
        f.instruction(&I::Return);
    };
    let fail_if = |f: &mut crate::emit::Function, status: u32, code: u32| {
        f.instruction(&I::If(BlockType::Empty));
        fail(f, status, code);
        f.instruction(&I::End);
    };

    // ---- the header (n_rows, the columns, the constants)
    f.instruction(&I::LocalGet(IN));
    f.instruction(&I::I32Load(mem(abi::IN_MAGIC_OFF, 2)));
    f.instruction(&I::I32Const(abi::IN_MAGIC as i32));
    f.instruction(&I::I32Ne);
    fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
    f.instruction(&I::LocalGet(IN));
    f.instruction(&I::I32Load(mem(abi::IN_N_COLS, 2)));
    f.instruction(&I::I32Const(ncols as i32));
    f.instruction(&I::I32Ne);
    fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
    f.instruction(&I::LocalGet(IN));
    f.instruction(&I::I32Load(mem(abi::IN_N_ARGS, 2)));
    f.instruction(&I::I32Const(n_consts as i32));
    f.instruction(&I::I32Ne);
    fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
    f.instruction(&I::LocalGet(IN));
    f.instruction(&I::I32Load(mem(abi::IN_N_ROWS, 2)));
    f.instruction(&I::LocalTee(N));
    f.instruction(&I::I32Const(0));
    f.instruction(&I::I32LtS); // n_rows <= 2^31 - 1
    fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);

    // the data_len check of a fixed-width / BOOL buffer: `required(len_local, tag_local) > data_len` -> INTERNAL
    let check_len = |f: &mut crate::emit::Function,
                     len: u32,
                     tag: u32,
                     dlen_at: &dyn Fn(&mut crate::emit::Function)| {
        f.instruction(&I::LocalGet(tag));
        f.instruction(&I::I32Const(abi::TAG_BOOL as i32));
        f.instruction(&I::I32Eq);
        f.instruction(&I::If(BlockType::Result(ValType::I32)));
        f.instruction(&I::LocalGet(len));
        f.instruction(&I::I32Const(7));
        f.instruction(&I::I32Add);
        f.instruction(&I::I32Const(3));
        f.instruction(&I::I32ShrU);
        f.instruction(&I::Else);
        f.instruction(&I::LocalGet(len));
        width_of_tag(f, tag);
        f.instruction(&I::I32Mul);
        f.instruction(&I::End);
        dlen_at(f);
        f.instruction(&I::I32GtU); // required > data_len
        fail_if(f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
    };
    // the lane's tag class (IC-1: the loader never converts a representation)
    let tag_class = |f: &mut crate::emit::Function, tag: u32, scalar: Scalar| {
        let (lo, hi) = match scalar {
            Scalar::Int => (abi::TAG_INT8, abi::TAG_UINT64),
            Scalar::Float => (abi::TAG_FLOAT32, abi::TAG_FLOAT64),
            Scalar::Bool => (abi::TAG_BOOL, abi::TAG_BOOL),
            Scalar::Str => (abi::TAG_UTF8, abi::TAG_UTF8),
        };
        f.instruction(&I::LocalGet(tag));
        f.instruction(&I::I32Const(lo as i32));
        f.instruction(&I::I32LtU);
        f.instruction(&I::LocalGet(tag));
        f.instruction(&I::I32Const(hi as i32));
        f.instruction(&I::I32GtU);
        f.instruction(&I::I32Or);
        fail_if(f, abi::ST_INTERNAL, abi::INTERNAL_BAD_TYPE_TAG);
    };

    // ---- the column descriptors at in + 16 + 48 c
    for (c, lane) in plan.columns.iter().enumerate() {
        let c = c as u32;
        let d = abi::IN_HEADER_SIZE + abi::COL_DESC_SIZE * c;
        let load_desc = |f: &mut crate::emit::Function, field: u32| {
            f.instruction(&I::LocalGet(IN));
            f.instruction(&I::I32Load(mem(d + field, 2)));
        };
        load_desc(&mut f, abi::COL_TYPE_TAG);
        f.instruction(&I::LocalSet(tag_l(c)));
        load_desc(&mut f, abi::COL_MISSING_KIND);
        f.instruction(&I::LocalTee(mk_l(c)));
        f.instruction(&I::I32Const(abi::MISSING_AS_PD_NA as i32));
        f.instruction(&I::I32GtU);
        fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_MISSING_KIND);
        load_desc(&mut f, abi::COL_LENGTH);
        f.instruction(&I::LocalGet(N));
        f.instruction(&I::I32Ne);
        fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
        let str_col = lane.scalar == Scalar::Str;
        let no_offsets: &[u32] = if str_col {
            &[abi::COL_REPR_TAGS, abi::COL_RESERVED]
        } else {
            &[abi::COL_REPR_TAGS, abi::COL_RESERVED, abi::COL_OFFSETS]
        };
        for field in no_offsets {
            load_desc(&mut f, *field);
            fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_RESERVED);
        }
        load_desc(&mut f, abi::COL_VALIDITY);
        f.instruction(&I::LocalSet(vptr_l(c)));
        load_desc(&mut f, abi::COL_DATA);
        f.instruction(&I::LocalSet(dptr_l(c)));
        // validity is present iff null_count != 0 (the wire rule)
        f.instruction(&I::LocalGet(vptr_l(c)));
        f.instruction(&I::I32Eqz);
        load_desc(&mut f, abi::COL_NULL_COUNT);
        f.instruction(&I::I32Eqz);
        f.instruction(&I::I32Ne);
        fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
        // by default the values are the column's own buffer (VTAG = TAG, VDPTR = DPTR, no value-level validity)
        f.instruction(&I::LocalGet(tag_l(c)));
        f.instruction(&I::LocalSet(vtag_l(c)));
        f.instruction(&I::LocalGet(dptr_l(c)));
        f.instruction(&I::LocalSet(vdptr_l(c)));
        f.instruction(&I::I32Const(0));
        f.instruction(&I::LocalSet(dvptr_l(c)));
        if str_col {
            // A.4 A4-E (E-5): a UTF8 column -- (n + 1) i32 offsets (DLEN holds their pointer: a str column has no
            // dictionary), offsets[0] == 0 and offsets[n] <= data_len; each row's slice is checked again per row.
            // No dictionary (a `category<str>` field is refused host-side, OQ-E3).
            load_desc(&mut f, abi::COL_DICT);
            fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_RESERVED);
            load_desc(&mut f, abi::COL_OFFSETS);
            f.instruction(&I::LocalTee(dlen_l(c)));
            f.instruction(&I::I32Eqz);
            fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
            f.instruction(&I::LocalGet(dlen_l(c)));
            f.instruction(&I::I32Load(mem(0, 2)));
            fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
            f.instruction(&I::LocalGet(dlen_l(c)));
            f.instruction(&I::LocalGet(N));
            f.instruction(&I::I32Const(4));
            f.instruction(&I::I32Mul);
            f.instruction(&I::I32Add);
            f.instruction(&I::I32Load(mem(0, 2)));
            load_desc(&mut f, abi::COL_DATA_LEN);
            f.instruction(&I::I32GtU);
            fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
        } else if k2 {
            // spine M4 (TO-SF4): a K2 field may be a DICT column -- i32 codes, the values in the dictionary
            // ColumnDesc (a numeric column of the lane's tag class, no dictionary of its own). A code's 0
            // validity bit OR its dictionary value's 0 validity bit is the field's missing row.
            f.instruction(&I::LocalGet(tag_l(c)));
            f.instruction(&I::I32Const(abi::TAG_DICT as i32));
            f.instruction(&I::I32Eq);
            f.instruction(&I::If(BlockType::Empty));
            {
                // the codes: n i32
                f.instruction(&I::LocalGet(N));
                f.instruction(&I::I32Const(4));
                f.instruction(&I::I32Mul);
                load_desc(&mut f, abi::COL_DATA_LEN);
                f.instruction(&I::I32GtU);
                fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
                load_desc(&mut f, abi::COL_DICT);
                f.instruction(&I::LocalTee(TMP));
                f.instruction(&I::I32Eqz);
                fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
                let dict_field = |f: &mut crate::emit::Function, field: u32| {
                    f.instruction(&I::LocalGet(TMP));
                    f.instruction(&I::I32Load(mem(field, 2)));
                };
                dict_field(&mut f, abi::COL_TYPE_TAG);
                f.instruction(&I::LocalSet(vtag_l(c)));
                dict_field(&mut f, abi::COL_LENGTH);
                f.instruction(&I::LocalSet(dlen_l(c)));
                dict_field(&mut f, abi::COL_DATA);
                f.instruction(&I::LocalSet(vdptr_l(c)));
                dict_field(&mut f, abi::COL_VALIDITY);
                f.instruction(&I::LocalSet(dvptr_l(c)));
                for field in [
                    abi::COL_REPR_TAGS,
                    abi::COL_RESERVED,
                    abi::COL_OFFSETS,
                    abi::COL_DICT,
                ] {
                    dict_field(&mut f, field);
                    fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_RESERVED);
                }
                f.instruction(&I::LocalGet(dvptr_l(c)));
                f.instruction(&I::I32Eqz);
                dict_field(&mut f, abi::COL_NULL_COUNT);
                f.instruction(&I::I32Eqz);
                f.instruction(&I::I32Ne);
                fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
                if fault("engine_dict_null_value_ignored") {
                    // mutant (TO-SF4): the dictionary's own validity is never read
                    f.instruction(&I::I32Const(0));
                    f.instruction(&I::LocalSet(dvptr_l(c)));
                }
                let dlen = dlen_l(c);
                let vtag = vtag_l(c);
                check_len(&mut f, dlen, vtag, &|f| {
                    f.instruction(&I::LocalGet(TMP));
                    f.instruction(&I::I32Load(mem(abi::COL_DATA_LEN, 2)));
                });
            }
            f.instruction(&I::Else);
            {
                load_desc(&mut f, abi::COL_DICT);
                fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_RESERVED);
                let tag = tag_l(c);
                check_len(&mut f, N, tag, &|f| {
                    f.instruction(&I::LocalGet(IN));
                    f.instruction(&I::I32Load(mem(d + abi::COL_DATA_LEN, 2)));
                });
            }
            f.instruction(&I::End);
        } else {
            load_desc(&mut f, abi::COL_DICT);
            fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_RESERVED);
            let tag = tag_l(c);
            check_len(&mut f, N, tag, &|f| {
                f.instruction(&I::LocalGet(IN));
                f.instruction(&I::I32Load(mem(d + abi::COL_DATA_LEN, 2)));
            });
        }
        // the VALUE tag is in the lane's tag class (a DICT's dictionary tag for a dictionary column)
        tag_class(&mut f, vtag_l(c), lane.scalar);
    }

    // ---- the constants (ArgSlots after the descriptors)
    for (j, lane) in plan.consts.iter().enumerate() {
        let slot = abi::IN_HEADER_SIZE + abi::COL_DESC_SIZE * ncols + abi::ARG_SLOT_SIZE * j as u32;
        f.instruction(&I::LocalGet(IN));
        f.instruction(&I::I32Load(mem(slot, 2)));
        f.instruction(&I::I32Const(lane.scalar.arg_tag() as i32));
        f.instruction(&I::I32Ne);
        fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_ARG_SLOT);
        let lc = const_base + j as u32;
        f.instruction(&I::LocalGet(IN));
        match lane.scalar {
            Scalar::Int => {
                f.instruction(&I::I64Load(mem(slot + 8, 3)));
                f.instruction(&I::LocalSet(lc));
            }
            Scalar::Float => {
                f.instruction(&I::F64Load(mem(slot + 8, 3)));
                f.instruction(&I::LocalSet(lc));
            }
            Scalar::Bool => {
                f.instruction(&I::I64Load(mem(slot + 8, 3)));
                f.instruction(&I::LocalTee(VI));
                f.instruction(&I::I64Const(1));
                f.instruction(&I::I64GtU); // a bool constant is exactly 0 or 1
                fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_ARG_SLOT);
                f.instruction(&I::LocalGet(VI));
                f.instruction(&I::I32WrapI64);
                f.instruction(&I::LocalSet(lc));
            }
            Scalar::Str => {
                // A.4 A4-E (R-A4-21): a `utf8` constant `(ptr u32, len u32)` is finished ONCE per batch call; its
                // view lives below the per-row mark, so it is valid for every row of this call (R-A4-4)
                f.instruction(&I::Drop);
                f.instruction(&I::LocalGet(IN));
                f.instruction(&I::I32Load(mem(slot + 8, 2)));
                f.instruction(&I::LocalGet(IN));
                f.instruction(&I::I32Load(mem(slot + 12, 2)));
                finish(&mut f);
                f.instruction(&I::LocalSet(lc));
            }
        }
    }

    // ---- reset the status globals (a stale flag never refuses or raises the next call)
    f.instruction(&I::I32Const(0));
    f.instruction(&I::GlobalSet(l.ovf));
    f.instruction(&I::I32Const(0));
    f.instruction(&I::GlobalSet(l.refuse));
    f.instruction(&I::I32Const(0));
    f.instruction(&I::GlobalSet(l.none_ret));
    if l.has_err_code {
        f.instruction(&I::I32Const(0));
        f.instruction(&I::GlobalSet(l.err_code));
    }
    if l.has_err_msg {
        f.instruction(&I::I32Const(0));
        f.instruction(&I::GlobalSet(l.err_msg));
    }

    // ---- the result buffers (8-aligned, zero-filled: deterministic bytes, padding bits 0)
    f.instruction(&I::GlobalGet(l.heap_global));
    f.instruction(&I::I32Const(7));
    f.instruction(&I::I32Add);
    f.instruction(&I::I32Const(-8));
    f.instruction(&I::I32And);
    f.instruction(&I::GlobalSet(l.heap_global));
    // rbytes = data_len of the result (int/float: 8n; bool: ceil(n/8)); allocate it rounded up to 8.
    // #625: every product goes through the ONE size guard (`emit::emit_sized_bytes`): an i32 `n * 8`
    // wraps for n >= 2**29 and `__alloc` would get a short size it cannot tell from a real one.
    if ret.scalar == Scalar::Bool {
        crate::emit::emit_size_guard(l.ovf, N, 1, 7, &mut f);
        f.instruction(&I::LocalGet(N));
        f.instruction(&I::I32Const(7));
        f.instruction(&I::I32Add);
        f.instruction(&I::I32Const(3));
        f.instruction(&I::I32ShrU);
    } else if ret.scalar == Scalar::Str {
        // A.4 A4-E (E-7): a utf8 result -- RDATA holds its (n + 1) i32 OFFSETS; the bytes are the committed region
        crate::emit::emit_sized_bytes(l.ovf, N, 4, 4, &mut f);
    } else {
        crate::emit::emit_sized_bytes(l.ovf, N, 8, 0, &mut f);
    }
    f.instruction(&I::LocalSet(RBYTES));
    let alloc8 = |f: &mut crate::emit::Function, size_local: u32, into: u32| {
        f.instruction(&I::LocalGet(size_local));
        f.instruction(&I::I32Const(7));
        f.instruction(&I::I32Add);
        f.instruction(&I::I32Const(-8));
        f.instruction(&I::I32And);
        f.instruction(&I::Call(l.alloc_idx));
        f.instruction(&I::LocalSet(into));
    };
    alloc8(&mut f, RBYTES, RDATA);
    // validity bytes = ceil(n/8)
    f.instruction(&I::LocalGet(N));
    f.instruction(&I::I32Const(7));
    f.instruction(&I::I32Add);
    f.instruction(&I::I32Const(3));
    f.instruction(&I::I32ShrU);
    f.instruction(&I::LocalSet(VBYTES));
    alloc8(&mut f, VBYTES, RVALID);
    // out of memory: since #625 `__alloc` itself fails (`__ovf = OVF_HEAP_EXHAUSTED` + trap, read by the host's
    // batch arm as `BatchOutOfMemory`) and never returns a pointer past the memory; this status arm stays as a
    // defence in depth
    f.instruction(&I::GlobalGet(l.heap_global));
    f.instruction(&I::I64ExtendI32U);
    f.instruction(&I::MemorySize(0));
    f.instruction(&I::I64ExtendI32U);
    f.instruction(&I::I64Const(65536));
    f.instruction(&I::I64Mul);
    f.instruction(&I::I64GtU);
    fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_OUT_OF_MEMORY);
    for (ptr, len) in [(RDATA, RBYTES), (RVALID, VBYTES)] {
        f.instruction(&I::LocalGet(ptr));
        f.instruction(&I::I32Const(0));
        f.instruction(&I::LocalGet(len));
        f.instruction(&I::MemoryFill(0));
    }
    f.instruction(&I::I32Const(0));
    f.instruction(&I::LocalSet(NULLC));
    f.instruction(&I::I32Const(0));
    f.instruction(&I::LocalSet(ROW));
    if has_str {
        // A.4 A4-E (E-6): everything above is RESIDENT (the InBatch, the constants' views) or the result's fixed
        // buffers; the committed result bytes start here, and every row's working memory starts at their end
        f.instruction(&I::GlobalGet(l.heap_global));
        f.instruction(&I::LocalTee(d0_l));
        f.instruction(&I::LocalSet(mark_l));
        if row_stats {
            f.instruction(&I::I32Const(0));
            f.instruction(&I::LocalSet(hwm_l));
            f.instruction(&I::I32Const(i32::MAX));
            f.instruction(&I::LocalSet(lwm_l));
        }
    }

    // set_bit(base_local): byte[base + (row >> 3)] |= 1 << (row & 7)
    let set_bit = |f: &mut crate::emit::Function, base: u32| {
        f.instruction(&I::LocalGet(base));
        f.instruction(&I::LocalGet(ROW));
        f.instruction(&I::I32Const(3));
        f.instruction(&I::I32ShrU);
        f.instruction(&I::I32Add);
        f.instruction(&I::LocalTee(TMP));
        f.instruction(&I::LocalGet(TMP));
        f.instruction(&I::I32Load8U(mem(0, 0)));
        f.instruction(&I::I32Const(1));
        f.instruction(&I::LocalGet(ROW));
        f.instruction(&I::I32Const(7));
        f.instruction(&I::I32And);
        f.instruction(&I::I32Shl);
        f.instruction(&I::I32Or);
        f.instruction(&I::I32Store8(mem(0, 0)));
    };
    // get_bit(base_local, at_local) -> i32 0/1 on the stack
    let get_bit = |f: &mut crate::emit::Function, base: u32, at: u32| {
        f.instruction(&I::LocalGet(base));
        f.instruction(&I::LocalGet(at));
        f.instruction(&I::I32Const(3));
        f.instruction(&I::I32ShrU);
        f.instruction(&I::I32Add);
        f.instruction(&I::I32Load8U(mem(0, 0)));
        f.instruction(&I::LocalGet(at));
        f.instruction(&I::I32Const(7));
        f.instruction(&I::I32And);
        f.instruction(&I::I32ShrU);
        f.instruction(&I::I32Const(1));
        f.instruction(&I::I32And);
    };

    // ---- the row loop
    f.instruction(&I::Block(BlockType::Empty)); // $done
    f.instruction(&I::Loop(BlockType::Empty)); // $row
    f.instruction(&I::LocalGet(ROW));
    f.instruction(&I::LocalGet(N));
    f.instruction(&I::I32GeU);
    f.instruction(&I::BrIf(1));
    // the row cursor FIRST (a trap is classified naming this row, R-A2-6)
    f.instruction(&I::LocalGet(OUT));
    f.instruction(&I::LocalGet(ROW));
    f.instruction(&I::I32Store(mem(abi::OUT_ROW, 2)));
    if has_str {
        if str_ret {
            // offsets[row] = the committed length so far (row i - 1's end; a skipped / None row commits nothing)
            f.instruction(&I::LocalGet(RDATA));
            f.instruction(&I::LocalGet(ROW));
            f.instruction(&I::I32Const(4));
            f.instruction(&I::I32Mul);
            f.instruction(&I::I32Add);
            f.instruction(&I::LocalGet(mark_l));
            f.instruction(&I::LocalGet(d0_l));
            f.instruction(&I::I32Sub);
            f.instruction(&I::I32Store(mem(0, 2)));
        }
        // R-A4-25: the per-row reset -- the previous row's temporaries are reclaimed, never a committed byte (the
        // row that stops the batch returns before this point is reached again, T-28)
        if fault("engine_str_reset_over_result") {
            // mutant (V-A4-13 reset-over-result): the reset rewinds to the start of the committed bytes
            f.instruction(&I::LocalGet(d0_l));
            f.instruction(&I::GlobalSet(l.heap_global));
        } else if !fault("engine_str_no_row_reset") {
            f.instruction(&I::LocalGet(mark_l));
            f.instruction(&I::GlobalSet(l.heap_global));
        }
    }
    for (c, col) in plan.columns.iter().enumerate() {
        let c = c as u32;
        f.instruction(&I::I64Const(0));
        f.instruction(&I::LocalSet(kind_l(c)));
        f.instruction(&I::LocalGet(ROW));
        f.instruction(&I::LocalSet(pos_l(c)));
        // the validity bit (1 when the column has no bitmap)
        f.instruction(&I::LocalGet(vptr_l(c)));
        f.instruction(&I::If(BlockType::Result(ValType::I32)));
        get_bit(&mut f, vptr_l(c), ROW);
        f.instruction(&I::Else);
        f.instruction(&I::I32Const(1));
        f.instruction(&I::End);
        f.instruction(&I::LocalSet(bit_l(c)));
        if k2 && col.scalar != Scalar::Str {
            // a DICT field: the code (bounds-checked) selects the dictionary slot; its value bit decides too
            f.instruction(&I::LocalGet(tag_l(c)));
            f.instruction(&I::I32Const(abi::TAG_DICT as i32));
            f.instruction(&I::I32Eq);
            f.instruction(&I::LocalGet(bit_l(c)));
            f.instruction(&I::I32And);
            f.instruction(&I::If(BlockType::Empty));
            {
                f.instruction(&I::LocalGet(dptr_l(c)));
                f.instruction(&I::LocalGet(ROW));
                f.instruction(&I::I32Const(4));
                f.instruction(&I::I32Mul);
                f.instruction(&I::I32Add);
                f.instruction(&I::I32Load(mem(0, 2)));
                f.instruction(&I::LocalTee(IDX));
                f.instruction(&I::LocalGet(dlen_l(c)));
                f.instruction(&I::I32GeU); // a negative code is a huge unsigned: out of range too
                fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
                f.instruction(&I::LocalGet(IDX));
                f.instruction(&I::LocalSet(pos_l(c)));
                f.instruction(&I::LocalGet(dvptr_l(c)));
                f.instruction(&I::If(BlockType::Empty));
                get_bit(&mut f, dvptr_l(c), IDX);
                f.instruction(&I::LocalSet(bit_l(c)));
                f.instruction(&I::End);
            }
            f.instruction(&I::End);
        }
        f.instruction(&I::LocalGet(bit_l(c)));
        f.instruction(&I::I32Eqz);
        f.instruction(&I::If(BlockType::Empty)); // a missing row of this column
        {
            // NONE_POSSIBLE: K1 -- a SKIPPED row (D-M3-4): result validity 0, the body is not called; K2 -- never
            // written by a host (a row is never skipped under apply): INTERNAL
            f.instruction(&I::LocalGet(mk_l(c)));
            f.instruction(&I::I32Eqz);
            f.instruction(&I::If(BlockType::Empty));
            if k2 {
                fail(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_MISSING_KIND);
            } else {
                f.instruction(&I::LocalGet(NULLC));
                f.instruction(&I::I32Const(1));
                f.instruction(&I::I32Add);
                f.instruction(&I::LocalSet(NULLC));
                f.instruction(&I::LocalGet(ROW));
                f.instruction(&I::I32Const(1));
                f.instruction(&I::I32Add);
                f.instruction(&I::LocalSet(ROW));
                f.instruction(&I::Br(2)); // continue $row (if -> if -> loop)
            }
            f.instruction(&I::End);
            // the missing kind must be the lane's own (else the host bound the wrong lane: INTERNAL)
            let want_mk = match (col.scalar, col.slot) {
                (_, Slot::None) => abi::MISSING_AS_NONE,
                (_, Slot::Na) => abi::MISSING_AS_PD_NA,
                // A.4 A4-E: a str lane's float `nan` object (pandas-3 `str` dtype)
                (_, Slot::Nan) => abi::MISSING_AS_NAN_FLOAT,
                (Scalar::Float, Slot::Plain) => abi::MISSING_AS_NAN_FLOAT,
                (_, Slot::Plain) => u32::MAX, // never: an int/bool/str plain lane observes no missing value
            };
            f.instruction(&I::LocalGet(mk_l(c)));
            f.instruction(&I::I32Const(want_mk as i32));
            f.instruction(&I::I32Ne);
            fail_if(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_MISSING_KIND);
            let kind = col.slot.kind();
            let kind = if fault("engine_optional_kind_dropped")
                || (col.scalar == Scalar::Str && fault("engine_str_missing_empty"))
            {
                0
            } else {
                kind
            };
            f.instruction(&I::I64Const(kind));
            f.instruction(&I::LocalSet(kind_l(c)));
        }
        f.instruction(&I::End);

        // the value (a missing slot carries the scalar zero; AS_NAN_FLOAT carries the canonical quiet NaN), read
        // at POS (the row, or a DICT field's code) from the VALUE buffer with the VALUE tag
        let (vtag, vdptr, pos, val) = (vtag_l(c), vdptr_l(c), pos_l(c), val_l(c));
        let load_value = |f: &mut crate::emit::Function| match col.scalar {
            Scalar::Int => {
                // switch on the tag: each arm leaves the i64 in VAL
                let arms: [(u32, I<'static>, u32); 8] = [
                    (abi::TAG_INT8, I::I64Load8S(mem(0, 0)), 1),
                    (abi::TAG_INT16, I::I64Load16S(mem(0, 1)), 2),
                    (abi::TAG_INT32, I::I64Load32S(mem(0, 2)), 4),
                    (abi::TAG_INT64, I::I64Load(mem(0, 3)), 8),
                    (abi::TAG_UINT8, I::I64Load8U(mem(0, 0)), 1),
                    (abi::TAG_UINT16, I::I64Load16U(mem(0, 1)), 2),
                    (abi::TAG_UINT32, I::I64Load32U(mem(0, 2)), 4),
                    (abi::TAG_UINT64, I::I64Load(mem(0, 3)), 8),
                ];
                for (tag, load, width) in arms {
                    f.instruction(&I::LocalGet(vtag));
                    f.instruction(&I::I32Const(tag as i32));
                    f.instruction(&I::I32Eq);
                    f.instruction(&I::If(BlockType::Empty));
                    f.instruction(&I::LocalGet(vdptr));
                    f.instruction(&I::LocalGet(pos));
                    f.instruction(&I::I32Const(width as i32));
                    f.instruction(&I::I32Mul);
                    f.instruction(&I::I32Add);
                    f.instruction(&load);
                    f.instruction(&I::LocalSet(val));
                    if tag == abi::TAG_UINT64 && !fault("engine_uint64_sign_wrap") {
                        // a value >= 2^63 does not fit the kernel's int (i64 until #38): refused, naming the row
                        f.instruction(&I::LocalGet(val));
                        f.instruction(&I::I64Const(0));
                        f.instruction(&I::I64LtS);
                        fail_if(f, abi::ST_REFUSED_OP, 4);
                    }
                    f.instruction(&I::End);
                }
            }
            Scalar::Float => {
                f.instruction(&I::LocalGet(vtag));
                f.instruction(&I::I32Const(abi::TAG_FLOAT32 as i32));
                f.instruction(&I::I32Eq);
                f.instruction(&I::If(BlockType::Result(ValType::F64)));
                f.instruction(&I::LocalGet(vdptr));
                f.instruction(&I::LocalGet(pos));
                f.instruction(&I::I32Const(4));
                f.instruction(&I::I32Mul);
                f.instruction(&I::I32Add);
                f.instruction(&I::F32Load(mem(0, 2)));
                f.instruction(&I::F64PromoteF32); // exact widening
                f.instruction(&I::Else);
                f.instruction(&I::LocalGet(vdptr));
                f.instruction(&I::LocalGet(pos));
                f.instruction(&I::I32Const(8));
                f.instruction(&I::I32Mul);
                f.instruction(&I::I32Add);
                f.instruction(&I::F64Load(mem(0, 3)));
                f.instruction(&I::End);
                f.instruction(&I::LocalSet(val));
            }
            Scalar::Bool => {
                get_bit(f, vdptr, pos);
                f.instruction(&I::LocalSet(val));
            }
            Scalar::Str => {
                // A.4 A4-E (R-A4-21): the row's in-place slice `data + offsets[i] .. data + offsets[i+1]`, checked
                // (monotone, inside data_len: else INTERNAL), finished by the ONE header writer (HostBytes)
                let offs = dlen_l(c);
                let at = |f: &mut crate::emit::Function, plus: i32| {
                    f.instruction(&I::LocalGet(offs));
                    f.instruction(&I::LocalGet(pos));
                    f.instruction(&I::I32Const(4));
                    f.instruction(&I::I32Mul);
                    f.instruction(&I::I32Add);
                    f.instruction(&I::I32Load(mem(plus as u32, 2)));
                };
                // the end offset must not precede the start, nor pass data_len
                at(f, 4);
                at(f, 0);
                f.instruction(&I::I32LtU);
                at(f, 4);
                f.instruction(&I::LocalGet(IN));
                f.instruction(&I::I32Load(mem(
                    abi::IN_HEADER_SIZE + abi::COL_DESC_SIZE * c + abi::COL_DATA_LEN,
                    2,
                )));
                f.instruction(&I::I32GtU);
                f.instruction(&I::I32Or);
                fail_if(f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
                f.instruction(&I::LocalGet(vdptr));
                at(f, 0);
                f.instruction(&I::I32Add);
                at(f, 4);
                at(f, 0);
                f.instruction(&I::I32Sub);
                finish(f);
                f.instruction(&I::LocalSet(val));
            }
        };
        f.instruction(&I::LocalGet(bit_l(c)));
        f.instruction(&I::If(BlockType::Empty));
        load_value(&mut f);
        f.instruction(&I::Else);
        match col.scalar {
            Scalar::Int => {
                f.instruction(&I::I64Const(0));
                f.instruction(&I::LocalSet(val));
            }
            Scalar::Float => {
                // AS_NAN_FLOAT: the observation IS float nan (the canonical quiet NaN 0x7ff8...); a None / NA
                // slot carries 0.0, never read as a value
                f.instruction(&I::LocalGet(mk_l(c)));
                f.instruction(&I::I32Const(abi::MISSING_AS_NAN_FLOAT as i32));
                f.instruction(&I::I32Eq);
                f.instruction(&I::If(BlockType::Result(ValType::F64)));
                f.instruction(&I::F64Const(f64::from_bits(0x7ff8_0000_0000_0000)));
                f.instruction(&I::Else);
                f.instruction(&I::F64Const(0.0f64));
                f.instruction(&I::End);
                f.instruction(&I::LocalSet(val));
            }
            Scalar::Bool => {
                f.instruction(&I::I32Const(0));
                f.instruction(&I::LocalSet(val));
            }
            Scalar::Str => {
                if fault("engine_str_missing_empty") {
                    // mutant (V-A4-11 annotation-trust): a missing row read as the finished `''`
                    f.instruction(&I::LocalGet(vdptr));
                    f.instruction(&I::I32Const(0));
                    finish(&mut f);
                } else {
                    // D-A7: a missing row is NEVER finished as a str; the view slot carries 0, read by no cell
                    // (every str cell tests the kind first)
                    f.instruction(&I::I32Const(0));
                }
                f.instruction(&I::LocalSet(val));
            }
        }
        f.instruction(&I::End);
    }

    // ---- the call: the column values, the constants, the kinds of the slot columns
    for c in 0..ncols {
        f.instruction(&I::LocalGet(val_l(c)));
    }
    for j in 0..n_consts {
        f.instruction(&I::LocalGet(const_base + j));
    }
    for &c in &plan.slots {
        f.instruction(&I::LocalGet(kind_l(c as u32)));
    }
    f.instruction(&I::Call(l.target_idx));
    match ret.scalar {
        Scalar::Int => f.instruction(&I::LocalSet(RESI)),
        Scalar::Float => f.instruction(&I::LocalSet(RESF)),
        Scalar::Bool | Scalar::Str => f.instruction(&I::LocalSet(RES32)),
    };
    if row_stats {
        // test-only (V-A4-13 witness validity): this row's working memory = its heap growth past the mark
        f.instruction(&I::GlobalGet(l.heap_global));
        f.instruction(&I::LocalGet(mark_l));
        f.instruction(&I::I32Sub);
        f.instruction(&I::LocalTee(slen_l));
        f.instruction(&I::LocalGet(hwm_l));
        f.instruction(&I::I32GtU);
        f.instruction(&I::If(BlockType::Empty));
        f.instruction(&I::LocalGet(slen_l));
        f.instruction(&I::LocalSet(hwm_l));
        f.instruction(&I::End);
        f.instruction(&I::LocalGet(slen_l));
        f.instruction(&I::LocalGet(lwm_l));
        f.instruction(&I::I32LtU);
        f.instruction(&I::If(BlockType::Empty));
        f.instruction(&I::LocalGet(slen_l));
        f.instruction(&I::LocalSet(lwm_l));
        f.instruction(&I::End);
    }

    // ---- the row's status: `__ovf` FIRST (R-A2-8), then `__err_code`
    if !fault("engine_ovf_ignore") {
        f.instruction(&I::GlobalGet(l.ovf));
        f.instruction(&I::If(BlockType::Empty));
        f.instruction(&I::GlobalGet(l.ovf));
        f.instruction(&I::I32Const(1));
        f.instruction(&I::I32Eq);
        fail_if(&mut f, abi::ST_REFUSED_OUTPUT, 2); // output-int64-overflow
        f.instruction(&I::GlobalGet(l.ovf));
        f.instruction(&I::I32Const(abi::OVF_INT_TRUEDIV));
        f.instruction(&I::I32Eq);
        fail_if(&mut f, abi::ST_REFUSED_OP, 6); // int-truediv-inexact
        fail(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_OVF);
        f.instruction(&I::End);
    }
    if l.has_err_code {
        let err = l.err_code;
        f.instruction(&I::GlobalGet(err));
        f.instruction(&I::If(BlockType::Empty));
        f.instruction(&I::LocalGet(OUT));
        f.instruction(&I::I32Const(abi::ST_RAISED as i32));
        f.instruction(&I::I32Store(mem(abi::OUT_STATUS, 2)));
        f.instruction(&I::LocalGet(OUT));
        f.instruction(&I::GlobalGet(err));
        f.instruction(&I::I32Store(mem(abi::OUT_CODE, 2)));
        if l.has_err_msg {
            let msg = l.err_msg;
            // `__err_msg` points at `[len:i32][utf-8]`: the record carries (ptr to the bytes, len)
            f.instruction(&I::GlobalGet(msg));
            f.instruction(&I::If(BlockType::Empty));
            f.instruction(&I::LocalGet(OUT));
            f.instruction(&I::GlobalGet(msg));
            f.instruction(&I::I32Const(4));
            f.instruction(&I::I32Add);
            f.instruction(&I::I32Store(mem(abi::OUT_MSG, 2)));
            f.instruction(&I::LocalGet(OUT));
            f.instruction(&I::GlobalGet(msg));
            f.instruction(&I::I32Load(mem(0, 2)));
            f.instruction(&I::I32Store(mem(abi::OUT_MSG_LEN, 2)));
            f.instruction(&I::End);
        }
        f.instruction(&I::I32Const(abi::ST_RAISED as i32));
        f.instruction(&I::Return);
        f.instruction(&I::End);
    }

    // ---- the result: an Optional return's None leaves validity 0
    let store = |f: &mut crate::emit::Function| {
        match ret.scalar {
            Scalar::Int => {
                f.instruction(&I::LocalGet(RDATA));
                f.instruction(&I::LocalGet(ROW));
                f.instruction(&I::I32Const(8));
                f.instruction(&I::I32Mul);
                f.instruction(&I::I32Add);
                f.instruction(&I::LocalGet(RESI));
                f.instruction(&I::I64Store(mem(0, 3)));
            }
            Scalar::Float => {
                f.instruction(&I::LocalGet(RDATA));
                f.instruction(&I::LocalGet(ROW));
                f.instruction(&I::I32Const(8));
                f.instruction(&I::I32Mul);
                f.instruction(&I::I32Add);
                f.instruction(&I::LocalGet(RESF));
                f.instruction(&I::F64Store(mem(0, 3)));
            }
            Scalar::Bool => {
                f.instruction(&I::LocalGet(RES32));
                f.instruction(&I::If(BlockType::Empty));
                set_bit(f, RDATA);
                f.instruction(&I::End);
            }
            Scalar::Str => {
                // A.4 A4-E (E-6 / E-7): COMMIT the row's result -- its bytes (wherever the view points: a
                // temporary, an input slice, a literal, a constant) are copied to the mark (`memory.copy` is a
                // memmove), the mark advances past them, and the next row's reset reclaims every temporary
                f.instruction(&I::LocalGet(RES32));
                f.instruction(&I::I32Load(mem(0, 2)));
                f.instruction(&I::LocalSet(sptr_l));
                f.instruction(&I::LocalGet(RES32));
                f.instruction(&I::I32Load(mem(4, 2)));
                f.instruction(&I::LocalSet(slen_l));
                if !fault("engine_str_no_row_reset") {
                    f.instruction(&I::LocalGet(mark_l));
                    f.instruction(&I::GlobalSet(l.heap_global));
                }
                // `__alloc` returns the mark (it never aligns) and grows memory to hold the committed bytes
                f.instruction(&I::LocalGet(slen_l));
                f.instruction(&I::Call(l.alloc_idx));
                f.instruction(&I::LocalSet(TMP));
                // out of memory (`memory.grow` refused): the host halves the chunk (R-A2-7). Since #625 `__alloc`
                // fails first (the cause-4 trap, the same `BatchOutOfMemory` on the host); kept as a defence in depth
                f.instruction(&I::GlobalGet(l.heap_global));
                f.instruction(&I::I64ExtendI32U);
                f.instruction(&I::MemorySize(0));
                f.instruction(&I::I64ExtendI32U);
                f.instruction(&I::I64Const(65536));
                f.instruction(&I::I64Mul);
                f.instruction(&I::I64GtU);
                fail_if(f, abi::ST_INTERNAL, abi::INTERNAL_OUT_OF_MEMORY);
                f.instruction(&I::LocalGet(TMP));
                f.instruction(&I::LocalGet(sptr_l));
                f.instruction(&I::LocalGet(slen_l));
                f.instruction(&I::MemoryCopy {
                    src_mem: 0,
                    dst_mem: 0,
                });
                f.instruction(&I::LocalGet(TMP));
                f.instruction(&I::LocalGet(slen_l));
                f.instruction(&I::I32Add);
                f.instruction(&I::LocalTee(mark_l));
                // R-A4-31: the committed length is an i32 Arrow offset (a loud refusal at the row past it)
                f.instruction(&I::LocalGet(d0_l));
                f.instruction(&I::I32Sub);
                f.instruction(&I::I32Const(0));
                f.instruction(&I::I32LtS);
                fail_if(f, abi::ST_REFUSED_OUTPUT, 3); // output-unrepresentable
            }
        }
        set_bit(f, RVALID);
    };
    if ret.scalar == Scalar::Str {
        // `str | None`: the view or 0 (A4-R's OptStr); 0 is `None` -> validity 0. A plain `str` return is never 0
        // (the typed checker refuses a `None` there; the fall-through is refused 3 by its helper)
        f.instruction(&I::LocalGet(RES32));
        f.instruction(&I::I32Eqz);
        f.instruction(&I::If(BlockType::Empty));
        if ret.slot == Slot::None {
            f.instruction(&I::LocalGet(NULLC));
            f.instruction(&I::I32Const(1));
            f.instruction(&I::I32Add);
            f.instruction(&I::LocalSet(NULLC));
        } else {
            fail(&mut f, abi::ST_INTERNAL, abi::INTERNAL_BAD_HEADER);
        }
        f.instruction(&I::Else);
        store(&mut f);
        f.instruction(&I::End);
    } else if ret.slot == Slot::None && !fault("engine_none_validity_kept") {
        // (mutant `engine_none_validity_kept`, V-A2-10: this branch is skipped, so a `None` return is stored as
        // the stub's zero with its validity bit 1)
        f.instruction(&I::GlobalGet(l.none_ret));
        f.instruction(&I::If(BlockType::Empty));
        f.instruction(&I::LocalGet(NULLC));
        f.instruction(&I::I32Const(1));
        f.instruction(&I::I32Add);
        f.instruction(&I::LocalSet(NULLC));
        f.instruction(&I::I32Const(0));
        f.instruction(&I::GlobalSet(l.none_ret));
        f.instruction(&I::Else);
        store(&mut f);
        f.instruction(&I::End);
    } else {
        store(&mut f);
    }
    f.instruction(&I::LocalGet(ROW));
    f.instruction(&I::I32Const(1));
    f.instruction(&I::I32Add);
    f.instruction(&I::LocalSet(ROW));
    f.instruction(&I::Br(0));
    f.instruction(&I::End); // loop
    f.instruction(&I::End); // block

    // ---- the result ColumnDesc at out + 24
    let put =
        |f: &mut crate::emit::Function, field: u32, push: &dyn Fn(&mut crate::emit::Function)| {
            f.instruction(&I::LocalGet(OUT));
            push(f);
            f.instruction(&I::I32Store(mem(abi::OUT_RESULT + field, 2)));
        };
    if has_str {
        // the heap ends at the committed bytes (the last row's temporaries reclaimed; the host restores it anyway)
        f.instruction(&I::LocalGet(mark_l));
        f.instruction(&I::GlobalSet(l.heap_global));
    }
    if str_ret {
        // offsets[n] = the whole committed length; the column: offsets, data = [D0, MARK)
        f.instruction(&I::LocalGet(RDATA));
        f.instruction(&I::LocalGet(N));
        f.instruction(&I::I32Const(4));
        f.instruction(&I::I32Mul);
        f.instruction(&I::I32Add);
        f.instruction(&I::LocalGet(mark_l));
        f.instruction(&I::LocalGet(d0_l));
        f.instruction(&I::I32Sub);
        f.instruction(&I::I32Store(mem(0, 2)));
        put(&mut f, abi::COL_OFFSETS, &|f| {
            f.instruction(&I::LocalGet(RDATA));
        });
    }
    if row_stats {
        // test-only (V-A4-13): the per-row working high / low water in the OutRecord's spare A / B words
        for (off, local) in [(abi::OUT_A, hwm_l), (abi::OUT_B, lwm_l)] {
            f.instruction(&I::LocalGet(OUT));
            f.instruction(&I::LocalGet(local));
            f.instruction(&I::I64ExtendI32U);
            f.instruction(&I::I64Store(mem(off, 3)));
        }
    }
    put(&mut f, abi::COL_TYPE_TAG, &|f| {
        f.instruction(&I::I32Const(ret.scalar.out_tag() as i32));
    });
    let out_mk = if ret.slot == Slot::None {
        abi::MISSING_AS_NONE
    } else {
        abi::MISSING_NONE_POSSIBLE
    };
    put(&mut f, abi::COL_MISSING_KIND, &|f| {
        f.instruction(&I::I32Const(out_mk as i32));
    });
    put(&mut f, abi::COL_LENGTH, &|f| {
        f.instruction(&I::LocalGet(N));
    });
    put(&mut f, abi::COL_NULL_COUNT, &|f| {
        f.instruction(&I::LocalGet(NULLC));
    });
    put(&mut f, abi::COL_VALIDITY, &|f| {
        // absent iff null_count == 0 (the wire rule)
        f.instruction(&I::LocalGet(RVALID));
        f.instruction(&I::I32Const(0));
        f.instruction(&I::LocalGet(NULLC));
        f.instruction(&I::Select);
    });
    if str_ret {
        put(&mut f, abi::COL_DATA, &|f| {
            f.instruction(&I::LocalGet(d0_l));
        });
        put(&mut f, abi::COL_DATA_LEN, &|f| {
            f.instruction(&I::LocalGet(mark_l));
            f.instruction(&I::LocalGet(d0_l));
            f.instruction(&I::I32Sub);
        });
    } else {
        put(&mut f, abi::COL_DATA, &|f| {
            f.instruction(&I::LocalGet(RDATA));
        });
        put(&mut f, abi::COL_DATA_LEN, &|f| {
            f.instruction(&I::LocalGet(RBYTES));
        });
    }
    f.instruction(&I::LocalGet(OUT));
    f.instruction(&I::I32Const(abi::ST_OK as i32));
    f.instruction(&I::I32Store(mem(abi::OUT_STATUS, 2)));
    f.instruction(&I::I32Const(abi::ST_OK as i32));
    f.instruction(&I::End);
    f
}

/// Push the byte width of the int tag in `tag_local` (INT8/UINT8 1 ... INT64/UINT64/FLOAT64 8,
/// FLOAT32 4); BOOL is handled by the caller.
fn width_of_tag(f: &mut crate::emit::Function, tag_local: u32) {
    // width = 1 << ((tag in {2,6}) ? 0 : (tag in {3,7}) ? 1 : (tag in {4,8,10}) ? 2 : 3)
    let in_set = |f: &mut crate::emit::Function, set: &[u32]| {
        for (k, t) in set.iter().enumerate() {
            f.instruction(&I::LocalGet(tag_local));
            f.instruction(&I::I32Const(*t as i32));
            f.instruction(&I::I32Eq);
            if k > 0 {
                f.instruction(&I::I32Or);
            }
        }
    };
    f.instruction(&I::I32Const(1));
    in_set(f, &[abi::TAG_INT8, abi::TAG_UINT8]);
    f.instruction(&I::If(BlockType::Result(ValType::I32)));
    f.instruction(&I::I32Const(0));
    f.instruction(&I::Else);
    in_set(f, &[abi::TAG_INT16, abi::TAG_UINT16]);
    f.instruction(&I::If(BlockType::Result(ValType::I32)));
    f.instruction(&I::I32Const(1));
    f.instruction(&I::Else);
    in_set(f, &[abi::TAG_INT32, abi::TAG_UINT32, abi::TAG_FLOAT32]);
    f.instruction(&I::If(BlockType::Result(ValType::I32)));
    f.instruction(&I::I32Const(2));
    f.instruction(&I::Else);
    f.instruction(&I::I32Const(3));
    f.instruction(&I::End);
    f.instruction(&I::End);
    f.instruction(&I::End);
    f.instruction(&I::I32Shl);
}

/// `engine_refuse_as_exc` (V-A2-5d's paired control, test-faults builds only): channel R mapped onto channel E.
/// The refusal stub sets `__err_code` to `code` (TypeError) and returns its type's zero instead of setting
/// `__refuse` and trapping, so the refusal becomes an exception a user `except` can catch.
#[cfg(feature = "test-faults")]
pub(crate) fn refuse_as_exc_body(
    stub: Stub,
    err_global: u32,
    code: i32,
) -> Option<crate::emit::Function> {
    let Stub::Refuse(s) = stub else {
        return None;
    };
    if !fault("engine_refuse_as_exc") {
        return None;
    }
    let mut f = crate::emit::Function::new(vec![]);
    f.instruction(&I::I32Const(code));
    f.instruction(&I::GlobalSet(err_global));
    match s {
        Scalar::Int => f.instruction(&I::I64Const(0)),
        Scalar::Float => f.instruction(&I::F64Const(0.0f64)),
        Scalar::Bool | Scalar::Str => f.instruction(&I::I32Const(0)),
    };
    f.instruction(&I::End);
    Some(f)
}

/// The stub body of an intrinsic (see [`Stub`]); `refuse_global` / `none_global` are the engine globals.
pub(crate) fn stub_body(stub: Stub, refuse_global: u32, none_global: u32) -> crate::emit::Function {
    let mut f = crate::emit::Function::new(vec![]);
    match stub {
        Stub::Refuse(_) => {
            f.instruction(&I::LocalGet(0));
            f.instruction(&I::I32WrapI64);
            f.instruction(&I::GlobalSet(refuse_global));
            f.instruction(&I::Unreachable);
        }
        Stub::NoneRet(s) => {
            f.instruction(&I::I32Const(1));
            f.instruction(&I::GlobalSet(none_global));
            match s {
                Scalar::Int => f.instruction(&I::I64Const(0)),
                Scalar::Float => f.instruction(&I::F64Const(0.0f64)),
                Scalar::Bool | Scalar::Str => f.instruction(&I::I32Const(0)),
            };
        }
    }
    f.instruction(&I::End);
    f
}

/// E9: `try: B` / `except ...: H` / `else: E` (no `finally`) as CPython compiles it (`Python/codegen.c`,
/// `codegen_try_except`): the handlers protect `B` only; `E` runs after `B` completes NORMALLY (not after a `return`,
/// `break` or `continue` leaves it, not after a handler ran), and an exception of `E` is not caught by them. The
/// engine form: a reserved flag, cleared before the `try`, set as the body's last statement, read by an `if` after
/// it -- exactly that control flow, so the WASM try lowering (which has no `else`) is reused unchanged. A
/// `try` / `finally` is left as is (refused downstream). Nested blocks are rewritten; nested defs are not.
fn desugar_try_else(body: Vec<Stmt>, n: &mut usize) -> Vec<Stmt> {
    let mut out = Vec::with_capacity(body.len());
    for s in body {
        let span = s.span;
        let kind = match s.kind {
            StmtKind::Try {
                body,
                handlers,
                else_body: Some(orelse),
                finally_body: None,
            } => {
                let flag = engine_name(NameClass::Kind, format_args!("tryelse{}", *n));
                *n += 1;
                let set = |v: bool| {
                    Stmt::new(
                        StmtKind::Assign {
                            targets: vec![Expr::name(flag.clone(), span)],
                            value: Expr::new(ExprKind::BoolLiteral(v), span),
                        },
                        span,
                    )
                };
                out.push(set(false));
                let mut tb = desugar_try_else(body, n);
                if fault("engine_try_else_flag_first") {
                    tb.insert(0, set(true)); // MUTANT: the flag set before the body runs
                } else if fault("engine_try_else_inside") {
                    tb.extend(desugar_try_else(orelse.clone(), n)); // MUTANT: `else` under the handlers
                    tb.push(set(false));
                } else {
                    tb.push(set(true));
                }
                let handlers = handlers
                    .into_iter()
                    .map(|mut h| {
                        h.body = desugar_try_else(std::mem::take(&mut h.body), n);
                        h
                    })
                    .collect();
                out.push(Stmt::new(
                    StmtKind::Try {
                        body: tb,
                        handlers,
                        else_body: None,
                        finally_body: None,
                    },
                    span,
                ));
                StmtKind::If {
                    test: Expr::name(flag, span),
                    body: desugar_try_else(orelse, n),
                    elif_clauses: Vec::new(),
                    else_body: None,
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => StmtKind::Try {
                body: desugar_try_else(body, n),
                handlers: handlers
                    .into_iter()
                    .map(|mut h| {
                        h.body = desugar_try_else(std::mem::take(&mut h.body), n);
                        h
                    })
                    .collect(),
                else_body: else_body.map(|b| desugar_try_else(b, n)),
                finally_body: finally_body.map(|b| desugar_try_else(b, n)),
            },
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => StmtKind::If {
                test,
                body: desugar_try_else(body, n),
                elif_clauses: elif_clauses
                    .into_iter()
                    .map(|(t, b)| (t, desugar_try_else(b, n)))
                    .collect(),
                else_body: else_body.map(|b| desugar_try_else(b, n)),
            },
            StmtKind::While {
                test,
                body,
                else_body,
            } => StmtKind::While {
                test,
                body: desugar_try_else(body, n),
                else_body: else_body.map(|b| desugar_try_else(b, n)),
            },
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                is_async,
            } => StmtKind::For {
                target,
                iter,
                body: desugar_try_else(body, n),
                else_body: else_body.map(|b| desugar_try_else(b, n)),
                is_async,
            },
            other => other,
        };
        out.push(Stmt::new(kind, span));
    }
    out
}

/// The reserved prefix of the hidden str local of [`desugar_str_iter`]: the typed str checker admits a binding of a
/// name with this prefix only to a `str` value (`str_subset.rs`, `bind`).
pub const STR_ITER_SEQ: &str = "$pyths_iterseq";

/// E9: `for c in reversed(S)`, `for i, c in enumerate(S)` and `for i, c in enumerate(reversed(S))` over a STR `S`,
/// as CPython runs them: `reversed(S)` is `Objects/enumobject.c:reversed_new_impl` -> the sequence protocol over
/// `len(S)` / `S[k]` from the end (a str has no `__reversed__`), `enumerate` (`enum_next`) pairs a counter from 0 with
/// each item, the target is unpacked left to right. `S` is evaluated once and a str is immutable, so the engine form
/// is an index loop over a hidden str local (`$pyths_iterseq<n>`, which the typed str checker admits only as a
/// `str`: a list, whose live length CPython's iterators observe, is refused) -- `len` / `range` / `S[k]` are the
/// admitted str forms. `else`, `break` and `continue` keep their meaning; after the loop the targets hold the last
/// item, and stay unbound after zero iterations, as in CPython.
fn desugar_str_iter(body: Vec<Stmt>, n: &mut usize) -> Vec<Stmt> {
    fn call1<'e>(e: &'e Expr, name: &str) -> Option<&'e Expr> {
        match &e.kind {
            ExprKind::Call {
                func, args, kwargs, ..
            } if kwargs.is_empty()
                && args.len() == 1
                && matches!(&func.kind, ExprKind::Name(f) if f == name) =>
            {
                Some(&args[0])
            }
            _ => None,
        }
    }
    let mut out = Vec::with_capacity(body.len());
    for s in body {
        let span = s.span;
        let kind = match s.kind {
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                is_async: false,
            } => {
                // (counter target, item target, the str, reversed?)
                let shape: Option<(Option<Expr>, Expr, Expr, bool)> =
                    if let Some(inner) = call1(&iter, "enumerate") {
                        match &target.kind {
                            ExprKind::Tuple(ts)
                                if ts.len() == 2
                                    && ts.iter().all(|t| matches!(t.kind, ExprKind::Name(_))) =>
                            {
                                let (x, rev) = match call1(inner, "reversed") {
                                    Some(x) => (x.clone(), true),
                                    None => (inner.clone(), false),
                                };
                                Some((Some(ts[0].clone()), ts[1].clone(), x, rev))
                            }
                            _ => None,
                        }
                    } else if let Some(x) = call1(&iter, "reversed") {
                        matches!(target.kind, ExprKind::Name(_))
                            .then(|| (None, target.clone(), x.clone(), true))
                    } else {
                        None
                    };
                let body = desugar_str_iter(body, n);
                let else_body = else_body.map(|b| desugar_str_iter(b, n));
                match shape {
                    None => StmtKind::For {
                        target,
                        iter,
                        body,
                        else_body,
                        is_async: false,
                    },
                    Some((counter, item, x, rev)) => {
                        let k = *n;
                        *n += 1;
                        let seq = format!("{STR_ITER_SEQ}{k}");
                        let len = engine_name(NameClass::Kind, format_args!("iterlen{k}"));
                        let j = engine_name(NameClass::Kind, format_args!("iterj{k}"));
                        let name = |v: &str| Expr::name(v.to_string(), span);
                        let assign = |t: Expr, v: Expr| {
                            Stmt::new(
                                StmtKind::Assign {
                                    targets: vec![t],
                                    value: v,
                                },
                                span,
                            )
                        };
                        let call = |f: &str, a: Expr| {
                            Expr::new(
                                ExprKind::Call {
                                    func: Box::new(name(f)),
                                    args: vec![a],
                                    kwargs: Vec::new(),
                                    optional: false,
                                },
                                span,
                            )
                        };
                        let bin = |l: Expr, op: BinOp, r: Expr| {
                            Expr::new(
                                ExprKind::BinOp {
                                    left: Box::new(l),
                                    op,
                                    right: Box::new(r),
                                },
                                span,
                            )
                        };
                        out.push(assign(name(&seq), x));
                        out.push(assign(name(&len), call("len", name(&seq))));
                        let idx = if rev && !fault("engine_str_iter_forward") {
                            bin(
                                bin(
                                    name(&len),
                                    BinOp::Sub,
                                    Expr::new(ExprKind::IntLiteral(1), span),
                                ),
                                BinOp::Sub,
                                name(&j),
                            )
                        } else {
                            name(&j)
                        };
                        let elem = Expr::new(
                            ExprKind::Subscript {
                                value: Box::new(name(&seq)),
                                index: Box::new(idx),
                                optional: false,
                            },
                            span,
                        );
                        let mut lb = Vec::with_capacity(body.len() + 2);
                        if let Some(c) = counter {
                            let cv = if fault("engine_str_iter_counter_off") {
                                // MUTANT: the enumerate counter from 1
                                bin(
                                    name(&j),
                                    BinOp::Add,
                                    Expr::new(ExprKind::IntLiteral(1), span),
                                )
                            } else {
                                name(&j)
                            };
                            lb.push(assign(c, cv));
                        }
                        lb.push(assign(item, elem));
                        lb.extend(body);
                        StmtKind::For {
                            target: name(&j),
                            iter: call("range", name(&len)),
                            body: lb,
                            else_body,
                            is_async: false,
                        }
                    }
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => StmtKind::Try {
                body: desugar_str_iter(body, n),
                handlers: handlers
                    .into_iter()
                    .map(|mut h| {
                        h.body = desugar_str_iter(std::mem::take(&mut h.body), n);
                        h
                    })
                    .collect(),
                else_body: else_body.map(|b| desugar_str_iter(b, n)),
                finally_body: finally_body.map(|b| desugar_str_iter(b, n)),
            },
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => StmtKind::If {
                test,
                body: desugar_str_iter(body, n),
                elif_clauses: elif_clauses
                    .into_iter()
                    .map(|(t, b)| (t, desugar_str_iter(b, n)))
                    .collect(),
                else_body: else_body.map(|b| desugar_str_iter(b, n)),
            },
            StmtKind::While {
                test,
                body,
                else_body,
            } => StmtKind::While {
                test,
                body: desugar_str_iter(body, n),
                else_body: else_body.map(|b| desugar_str_iter(b, n)),
            },
            other => other,
        };
        out.push(Stmt::new(kind, span));
    }
    out
}

/// The explicit feature set an engine module validates under (R-A3-3; exceptions are admitted for the
/// M1b module shape, though an M3 module carries none). `gc`, `memory64`, `threads`, `simd`, `tail_call`,
/// `function_references`, `multi_memory` and `legacy_exceptions` are off.
pub fn engine_features() -> wasmparser::WasmFeatures {
    use wasmparser::WasmFeatures as F;
    F::FLOATS
        | F::MUTABLE_GLOBAL
        | F::SIGN_EXTENSION
        | F::SATURATING_FLOAT_TO_INT
        | F::MULTI_VALUE
        | F::BULK_MEMORY
        | F::REFERENCE_TYPES
        | F::EXCEPTIONS
}

/// Validate an engine module under [`engine_features`] and the import rule (R-A3-1: NO import at all).
pub fn check_engine_module(bytes: &[u8]) -> Result<(), EngineRefusal> {
    let mut v = wasmparser::Validator::new_with_features(engine_features());
    v.validate_all(bytes).map_err(|e| {
        refuse(
            R_NOT_COMPILABLE,
            format!("the engine module does not validate under the engine feature allowlist: {e}"),
        )
    })?;
    let mut imports = Vec::new();
    for payload in wasmparser::Parser::new(0).parse_all(bytes) {
        if let Ok(wasmparser::Payload::ImportSection(r)) = payload {
            for imp in r.into_iter().flatten() {
                imports.push(format!("{}.{}", imp.module, imp.name));
            }
        }
    }
    // test-faults builds only (V-A3-1's planted fault): the import refusal skipped
    if !imports.is_empty() && !fault("engine_math_host_import+engine_import_rule_off") {
        return Err(refuse(
            R_IMPORT,
            format!(
                "an engine kernel imports nothing (the kernel ABI is host-neutral); this one needs {} (a dict or \
                 another host capability)",
                imports.join(", ")
            ),
        ));
    }
    Ok(())
}
