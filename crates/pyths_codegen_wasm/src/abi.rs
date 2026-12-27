//! The WASM ABI contract constants — the SINGLE EMITTED SOURCE (spec
//! 13-09-26-lib-selfcontained-pip-wheel, requirements §5.6, plan §M2.1; rev-4
//! opus B1 option (a)).
//!
//! Every module the compiler emits carries (i) a `pyths.abi` custom section
//! (`{abi, list_layout, array_layout, compiler, history, exports}` as canonical JSON,
//! [`abi_section_json_with`]; spine 2.7a appended the per-export `exports` rows LAST) and (ii) an exported immutable i32 global
//! `__pyths_abi` (the major). The generated JS glue inlines the same three
//! contract fields as `__PYTHS_ABI` and refuses a module whose section
//! disagrees; the pip runtime (`pythscribe/runtime/abi.py`) and the browser
//! shim (`pythscribe/ffi/list_buffer.mjs`) keep DECLARED MIRRORS of the layout
//! strings at their K7 homes and compare the section at load — major AND both
//! layout strings, field by field — so a module built by a compiler with a
//! different memory layout fails LOUD at load, never silently misreads.
//!
//! The layout *truth* lives in `emit.rs` (list `[len:i32][cap:i32][elems]`) and
//! `bridge.rs` (array header `[dtype@0][ndim@4][shape0@8][shape1@12]`), bound
//! byte-wise by `bridge_test.rs::test_bridge_array_header_layout_byte_agreement`
//! and the Lean marshalling table; this module binds the LABELS. The rule
//! (gated by the tests below + `tests/pythscribe/abi_golden.json`): a layout
//! string may change ONLY together with a NEW row in [`ABI_HISTORY`] carrying a
//! NEW major — never by editing a past row, never without a row.

/// The ABI major this compiler emits. Bump together with a new [`ABI_HISTORY`] row.
pub const PYTHS_ABI_MAJOR: u32 = 1;

/// The list-buffer layout label (`[len:i32 LE][cap:i32 LE][elements...]`, i64 /
/// f64 / i32-bool elements). Mirrors: `pythscribe/runtime/__init__.py::LAYOUT_VERSION`,
/// `list_buffer.mjs::LAYOUT_VERSION` (three byte-identical copies).
pub const LIST_LAYOUT_VERSION: &str = "pyths-0.2.4-list-v1";

/// The typed-array header layout label (`[dtype@0][ndim@4][shape0@8][shape1@12]`,
/// elements @16). Mirrors: `pythscribe/runtime/array_buffer.py::ARRAY_LAYOUT_VERSION`,
/// `list_buffer.mjs::ARRAY_LAYOUT_VERSION`.
pub const ARRAY_LAYOUT_VERSION: &str = "pyths-0.2.5-array-v2";

/// Every (major, list_layout, array_layout) triple ever shipped, oldest first.
/// The LAST row MUST equal the current constants (`abi_history_last_row_is_current`);
/// past rows are immutable (`abi_history_first_row_is_the_v1_contract` + the
/// committed Python golden `tests/pythscribe/abi_golden.json`).
pub const ABI_HISTORY: &[(u32, &str, &str)] = &[(1, "pyths-0.2.4-list-v1", "pyths-0.2.5-array-v2")];

/// Name of the custom section carrying the contract.
/// #493a channel R (C.19/C.21/E.14) — THE refusal-reason registry (the spine's `REFUSAL_REASONS`,
/// A3.6.5): the ids a kernel writes into the exported `__refuse` i32 global right before its
/// `unreachable`, and that every host names when it throws the refusal (glue/shim
/// `PythscribeRefused`, pip `WasmRefused(.wasm_refuse_code)`). APPEND-ONLY: an id is never
/// renumbered, reused or renamed. Pinned BY VALUE, four ways, against
/// `crates/pyths_codegen_wasm/src/settle_call.js` (+ its synced shim copies and the built Gradio
/// chunk) and `pythscribe/runtime/status.py::REFUSAL_REASONS` by
/// `tests/pythscribe/test_server_err_code_508.py` (NC20). Its first user is C.19 (M3).
pub const REFUSAL_REASONS: &[(u32, &str)] = &[
    (1, "complex-result"),
    // spine M3 (plan `plans/PLAN_spine_M3.md` D-M3-5): the engine batch entry's OutRecord `code` for
    // `REFUSED_OUTPUT` / `REFUSED_OP`, and the in-kernel channel-R ids of the engine helpers.
    (2, "output-int64-overflow"),
    (3, "output-unrepresentable"),
    (4, "uint64-out-of-range"),
    (5, "na-operation"),
    (6, "int-truediv-inexact"),
    // #493b Mb1a (requirements §2 "Loud rows (element kinds)", OD5(a)): the channel-R refusals of the
    // NumPy element cells (`crate::emit::numrepr_np::REFUSE_*`); each is one loud kind of `loud_pred.py`.
    (7, "np-int-zero-div"),
    (8, "np64-wrap"),
    (9, "np-f64-zero-div"),
    (10, "f32-zero-div"),
    (11, "np64-pow-overflow"),
    (12, "np64-shift-wrap"),
    (13, "np-unsafe-store"),
    (14, "agree-refuse"),
];

/// Spine M3 (R-A2-6, M3.2): the `pyths-0.2.10-arrow-batch-v1` kernel ABI in linear memory, declared ONCE
/// here and mirrored by `pythscribe/data/layout.py` (the full-tuple drift gate
/// `tests/pythscribe/data_engine/test_m2_layout.py::test_layout_matches_abi_rs`). All integers are LE, a
/// "ptr" is a u32 offset into memory 0 (0 = absent), every descriptor and buffer is 8-aligned.
pub const ARROW_LAYOUT_VERSION: &str = "pyths-0.2.10-arrow-batch-v1";
/// The `arrow_layout` ledger (its OWN history; [`ABI_HISTORY`] is untouched, V-A2-6b): every
/// (generation, label) ever shipped, oldest first. The LAST row equals [`ARROW_LAYOUT_VERSION`].
pub const ARROW_HISTORY: &[(u32, &str)] = &[(1, "pyths-0.2.10-arrow-batch-v1")];

/// A.4 (spec 22-10-26-lib-a4-string-subset, R-A4-13): the str layout label — the 16-byte in-kernel
/// VIEW header (`[u32 ptr][u32 len][i32 flag][u32 cplen]`, §4.1, `str_view.rs`) plus the scalar
/// host record `[u32 len][UTF-8 bytes]` in both directions with `0` = None (D-A3). Carried as the
/// optional `str_layout` field, REQUIRED iff an export row has a `str` param or a `str` /
/// `str | None` return; mirrored by `pythscribe/runtime/abi.py::STR_LAYOUT_VERSION`, the glue's
/// `__PYTHS_ABI.str_layout` and `list_buffer.mjs::STR_LAYOUT_VERSION`. A numeric module never
/// carries it (identical emission, R-A4-55).
pub const STR_LAYOUT_VERSION: &str = "pyths-0.2.10-str-v1";
/// The `str_layout` ledger (its OWN history, the `arrow_layout` precedent; [`ABI_HISTORY`] is
/// untouched): every (generation, label) ever shipped, oldest first. The LAST row equals
/// [`STR_LAYOUT_VERSION`] (`str_history_last_row_is_current`).
pub const STR_HISTORY: &[(u32, &str)] = &[(1, "pyths-0.2.10-str-v1")];
pub const IN_MAGIC: u32 = 0x3142_5850; // "PXB1"
pub const IN_HEADER_SIZE: u32 = 16;
pub const IN_MAGIC_OFF: u32 = 0;
pub const IN_N_ROWS: u32 = 4;
pub const IN_N_COLS: u32 = 8;
pub const IN_N_ARGS: u32 = 12;
pub const COL_DESC_SIZE: u32 = 48;
pub const COL_TYPE_TAG: u32 = 0;
pub const COL_MISSING_KIND: u32 = 4;
pub const COL_LENGTH: u32 = 8;
pub const COL_NULL_COUNT: u32 = 12;
pub const COL_VALIDITY: u32 = 16;
pub const COL_OFFSETS: u32 = 20;
pub const COL_DATA: u32 = 24;
pub const COL_DATA_LEN: u32 = 28;
pub const COL_DICT: u32 = 32;
pub const COL_AUX: u32 = 36;
pub const COL_REPR_TAGS: u32 = 40;
pub const COL_RESERVED: u32 = 44;
pub const ARG_SLOT_SIZE: u32 = 16;
pub const OUT_RECORD_SIZE: u32 = 96;
pub const OUT_STATUS: u32 = 0;
pub const OUT_ROW: u32 = 4;
pub const OUT_CODE: u32 = 8;
pub const OUT_MSG: u32 = 12;
pub const OUT_MSG_LEN: u32 = 16;
pub const OUT_EXC_OBJ: u32 = 20;
pub const OUT_RESULT: u32 = 24;
pub const OUT_KIND: u32 = 72;
pub const OUT_CTX_STR: u32 = 76;
pub const OUT_A: u32 = 80;
pub const OUT_B: u32 = 88;
pub const ST_OK: u32 = 0;
pub const ST_RAISED: u32 = 1;
pub const ST_REFUSED_OUTPUT: u32 = 2;
pub const ST_INTERNAL: u32 = 3;
pub const ST_REFUSED_OP: u32 = 4;
pub const MISSING_NONE_POSSIBLE: u32 = 0;
pub const MISSING_AS_NONE: u32 = 1;
pub const MISSING_AS_NAN_FLOAT: u32 = 2;
pub const MISSING_AS_PD_NA: u32 = 3;
pub const TAG_BOOL: u32 = 1;
pub const TAG_INT8: u32 = 2;
pub const TAG_INT16: u32 = 3;
pub const TAG_INT32: u32 = 4;
pub const TAG_INT64: u32 = 5;
pub const TAG_UINT8: u32 = 6;
pub const TAG_UINT16: u32 = 7;
pub const TAG_UINT32: u32 = 8;
pub const TAG_UINT64: u32 = 9;
pub const TAG_FLOAT32: u32 = 10;
pub const TAG_FLOAT64: u32 = 11;
pub const TAG_UTF8: u32 = 12;
pub const TAG_DICT: u32 = 13;
pub const TAG_TIMESTAMP: u32 = 14;
pub const REPR_NONE: u32 = 1;
pub const REPR_BOOL: u32 = 2;
pub const REPR_INT: u32 = 3;
pub const REPR_FLOAT: u32 = 4;
pub const REPR_STR: u32 = 5;
/// The `ST_INTERNAL` codes the batch entry writes (host-internal: the OutRecord `code` of an INTERNAL
/// status names WHICH structural check failed; never a refusal id, never an exception code).
pub const INTERNAL_OUT_OF_MEMORY: u32 = 1;
pub const INTERNAL_BAD_HEADER: u32 = 2;
pub const INTERNAL_BAD_TYPE_TAG: u32 = 3;
pub const INTERNAL_BAD_MISSING_KIND: u32 = 4;
pub const INTERNAL_BAD_ARG_SLOT: u32 = 5;
pub const INTERNAL_BAD_RESERVED: u32 = 6;
pub const INTERNAL_BAD_OVF: u32 = 7;
const _: () = assert!(OUT_RECORD_SIZE == 96 && OUT_B + 8 == OUT_RECORD_SIZE);
const _: () = assert!(OUT_RESULT + COL_DESC_SIZE == OUT_KIND);
const _: () = assert!(COL_RESERVED + 4 == COL_DESC_SIZE);
const _: () = assert!(
    OUT_RECORD_SIZE.is_multiple_of(8)
        && COL_DESC_SIZE.is_multiple_of(8)
        && IN_HEADER_SIZE.is_multiple_of(8)
);

/// G3 C8 — the `__ovf` (channel O) VALUE an out-of-range list-repeat count sets. Every host reads
/// `__ovf` by truthiness (an i64 overflow sets 1), so the reroute/refusal ORDER is unchanged; a host
/// with no exact arm reads the value only to name the cause. Pinned by value against
/// `pythscribe/runtime/status.py::OVF_LIST_REPEAT` (tests/pythscribe/test_g3_m1_spots.py).
pub const OVF_LIST_REPEAT: i32 = 2;

/// I4 / #520 (spec 15-10-26-lib-bigint-completion) -- the `__ovf` (channel O) VALUE an Int/Int `/` whose
/// operands are not both exact doubles sets (the exact quotient needs the arbitrary-precision authority).
/// Read by truthiness like every other `__ovf` value (the npm glue re-runs the exact JS twin); a host with no
/// exact arm (pip) reads it only to NAME the operation in its refusal. Pinned by value against
/// `pythscribe/runtime/status.py::OVF_INT_TRUEDIV` (tests/pythscribe/test_bigint_truediv_ovf.py).
pub const OVF_INT_TRUEDIV: i32 = 3;

/// The `__ovf` (channel O) VALUE of a heap allocation the kernel cannot hold: the bump pointer would pass
/// [`HEAP_LIMIT`] or `memory.grow` was refused. Unlike causes 1-3 it is set immediately before a trap
/// (`unreachable`): the allocating code never receives a pointer, so nothing is laid over live memory. Every
/// host's trap arm reads it right after channel R and settles it as channel O (the exact twin where the host has
/// one, else CPython's `MemoryError()` with an empty message; the engine batch arm: `BatchOutOfMemory`). Pinned by
/// value against `pythscribe/runtime/status.py::OVF_HEAP_EXHAUSTED` and `settle_call.js` `__OVF_CAUSES`.
pub const OVF_HEAP_EXHAUSTED: i32 = 4;

/// The highest value `__heap_ptr` may hold (and so the highest end of any allocation): `2**32 - 8`. A 32-bit
/// pointer cannot address past `2**32`, and every 8-align-up of the pointer (`(p + 7) & -8`, done by the string
/// lowering and by the hosts before an allocation) stays at or below this bound without wrapping.
pub const HEAP_LIMIT: u64 = (1u64 << 32) - 8;

/// The exported mutable i32 global a channel-R refusal sets (see [`REFUSAL_REASONS`]).
pub const REFUSE_GLOBAL_EXPORT: &str = "__refuse";

pub const ABI_SECTION_NAME: &str = "pyths.abi";

/// Name of the exported immutable i32 global carrying the major.
pub const ABI_GLOBAL_EXPORT: &str = "__pyths_abi";

/// The compiler version stamped into the section (the workspace version —
/// what `pyths --version` prints and what the pip runtime pins).
pub const COMPILER_VERSION: &str = env!("CARGO_PKG_VERSION");

/// A JSON string literal for an ASCII label. The labels are compile-time
/// constants restricted to `[A-Za-z0-9.-]` (asserted by `labels_are_plain_ascii`),
/// so no escaping is ever needed; the check keeps a future label honest.
fn json_str(s: &str) -> String {
    debug_assert!(
        s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'-' || b == b'_'),
        "ABI label {s:?} must be plain ASCII [A-Za-z0-9._-]"
    );
    format!("\"{s}\"")
}

/// The canonical `pyths.abi` payload: one JSON object, fields in this FIXED order
/// (`abi`, `list_layout`, `array_layout`, `compiler`, `history`), no whitespace.
/// The Rust round-trip test asserts the emitted section's bytes equal this string
/// exactly, so the emit path cannot drop or reorder a field.
pub fn abi_section_json() -> String {
    let history = ABI_HISTORY
        .iter()
        .map(|(major, list, array)| format!("[{},{},{}]", major, json_str(list), json_str(array)))
        .collect::<Vec<_>>()
        .join(",");
    format!(
        "{{\"abi\":{},\"list_layout\":{},\"array_layout\":{},\"compiler\":{},\"history\":[{}]}}",
        PYTHS_ABI_MAJOR,
        json_str(LIST_LAYOUT_VERSION),
        json_str(ARRAY_LAYOUT_VERSION),
        json_str(COMPILER_VERSION),
        history
    )
}

fn push_leb128_u32(mut v: u32, out: &mut Vec<u8>) {
    loop {
        let byte = (v & 0x7f) as u8;
        v >>= 7;
        if v == 0 {
            out.push(byte);
            break;
        }
        out.push(byte | 0x80);
    }
}

fn read_leb128_u32(bytes: &[u8], pos: usize) -> Option<(u32, usize)> {
    let mut result: u32 = 0;
    let mut shift = 0u32;
    for (i, &b) in bytes.get(pos..)?.iter().enumerate().take(5) {
        result |= u32::from(b & 0x7f) << shift;
        if b & 0x80 == 0 {
            return Some((result, i + 1));
        }
        shift += 7;
    }
    None
}

/// The fully encoded ROWS-LESS contract section (id 0 + size + name + [`abi_section_json`]).
/// Spine 2.7a: no module carries this form any more (`emit.rs` writes
/// [`module_section_json`]; `optimize.rs` re-appends the INPUT's own section, never a
/// constant); kept for the history tests and the `constant_section_reappend` control.
pub fn abi_section_bytes() -> Vec<u8> {
    let name = ABI_SECTION_NAME.as_bytes();
    let json = abi_section_json();
    let mut payload = Vec::with_capacity(name.len() + json.len() + 4);
    push_leb128_u32(name.len() as u32, &mut payload);
    payload.extend_from_slice(name);
    payload.extend_from_slice(json.as_bytes());
    let mut section = Vec::with_capacity(payload.len() + 6);
    section.push(0u8);
    push_leb128_u32(payload.len() as u32, &mut section);
    section.extend_from_slice(&payload);
    section
}

/// The payloads of every `pyths.abi` custom section in `bytes`, in order.
/// Fail-closed: malformed input yields whatever was found before the damage.
pub fn read_abi_sections(bytes: &[u8]) -> Vec<Vec<u8>> {
    let mut found = Vec::new();
    if bytes.len() < 8 || &bytes[0..4] != b"\0asm" {
        return found;
    }
    let mut i = 8;
    while i < bytes.len() {
        let id = bytes[i];
        i += 1;
        let Some((size, n)) = read_leb128_u32(bytes, i) else {
            return found;
        };
        i += n;
        let Some(end) = i.checked_add(size as usize) else {
            return found;
        };
        if end > bytes.len() {
            return found;
        }
        if id == 0 {
            if let Some((name_len, m)) = read_leb128_u32(bytes, i) {
                let name_start = i + m;
                if let Some(name_end) = name_start.checked_add(name_len as usize) {
                    if name_end <= end
                        && &bytes[name_start..name_end] == ABI_SECTION_NAME.as_bytes()
                    {
                        found.push(bytes[name_end..end].to_vec());
                    }
                }
            }
        }
        i = end;
    }
    found
}

// ---------------------------------------------------------------------------------------------
// Spine 2.7a M-B (plan `plans/PLAN_spine_2_7a.md` §1.5/§1.6): the `exports` field — one row per
// compiled function export, the MODULE as the one authority of its write-back set.
// ---------------------------------------------------------------------------------------------

/// The fields of one `exports` row, in their FIXED emitted order (§1.5).
pub const EXPORT_ROW_FIELDS: [&str; 9] = [
    "name",
    "kind",
    "kernel",
    "params",
    "returns",
    "mutates",
    "mutates_reason",
    "frozen",
    "numrepr",
];

/// One `exports` row. Built ONLY by [`ExportRow::new`] (whose asserts are release `assert!`s);
/// `numrepr` is `null` on every row in 2.7a (user decision Q-1 = b; #493a M4 fills it).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExportRow {
    pub name: String,
    /// `scalar` for every export 2.7a emits (`batch` is M3/M4's `__pyths_batch_*`).
    pub kind: &'static str,
    /// `K1` today (`K2` when M4 emits a row kernel).
    pub kernel: &'static str,
    /// `Type::canonical_spelling` of each RESOLVED param type, in order.
    pub params: Vec<String>,
    pub returns: String,
    /// Sorted indices the host must write back (§1.3 conservative composition).
    pub mutates: Vec<usize>,
    /// `None` iff the row was narrowed by the escape proof.
    pub mutates_reason: Option<String>,
    /// #493b Mb1a, contract gap G-B1 (`plans/PLAN_493_build.md` §6): the column is KEPT as a
    /// constant `false` (no manifest/ABI schema bump), and every reader refuses `true`
    /// (`pythscribe.runtime.frozen_bit_problem`, TO-B6 / NC-B56). No frozen arm exists.
    pub frozen: bool,
}

impl ExportRow {
    /// THE row constructor. `params` are the RESOLVED `(name, Type)` pairs the emitter lowered
    /// (`WasmFuncInfo.params`); `lists` is the §1.2 analysis of the same `def`, whose tracked set P
    /// comes from the SAME resolution (`pyths_hir::resolved_params`, the one P — never re-derived
    /// here). Composes through `MutatesRow::compose`, whose §1.3 invariants are release `assert!`s.
    pub fn new(
        name: &str,
        params: &[(String, pyths_types::types::Type)],
        return_type: &pyths_types::types::Type,
        lists: &pyths_hir::ListParamAnalysis,
    ) -> ExportRow {
        assert!(
            lists.all_idx.iter().all(|&i| i < params.len()),
            "ExportRow invariant: the write-back analysis of `{name}` tracks {:?}, outside its {} params",
            lists.all_idx,
            params.len()
        );
        let m = pyths_hir::MutatesRow::compose(lists);
        ExportRow {
            name: name.to_string(),
            kind: "scalar",
            kernel: "K1",
            params: params.iter().map(|(_, t)| t.canonical_spelling()).collect(),
            returns: return_type.canonical_spelling(),
            mutates: m.mutates,
            mutates_reason: m.mutates_reason,
            frozen: false,
        }
    }

    /// The canonical JSON of this row: [`EXPORT_ROW_FIELDS`] order, no whitespace.
    pub fn to_json(&self) -> String {
        let s = json_string;
        let params = self.params.iter().map(|p| s(p)).collect::<Vec<_>>();
        let mutates = self
            .mutates
            .iter()
            .map(usize::to_string)
            .collect::<Vec<_>>();
        format!(
            "{{\"name\":{},\"kind\":{},\"kernel\":{},\"params\":[{}],\"returns\":{},\"mutates\":[{}],\
             \"mutates_reason\":{},\"frozen\":{},\"numrepr\":null}}",
            s(&self.name),
            s(self.kind),
            s(self.kernel),
            params.join(","),
            s(&self.returns),
            mutates.join(","),
            self.mutates_reason.as_deref().map_or("null".to_string(), s),
            self.frozen
        )
    }
}

/// A JSON string literal for ANY `&str` (names, spellings, reasons): `"` and `\\` escaped, control
/// characters as `\\n`/`\\r`/`\\t`/`\\u00xx`, everything else (incl. non-ASCII) raw UTF-8 — the same bytes
/// `serde_json::to_string` writes (pinned by `json_string_matches_serde_json`). Hand-written so the shipped
/// lib carries no JSON dependency (a new dependency re-hashes every symbol the G1 production gate pins).
pub(crate) fn json_string(v: &str) -> String {
    let mut out = String::with_capacity(v.len() + 2);
    out.push('"');
    for c in v.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// The canonical `pyths.abi` payload WITH the `exports` field: the contract form
/// ([`abi_section_json`]) with `,"exports":[row,...]` appended as its LAST field. A.4: a module
/// with a `str` in an export signature carries `,"str_layout":<STR_LAYOUT_VERSION>` right before
/// `exports` (every other module's section is byte-unchanged).
pub fn abi_section_json_with(rows: &[ExportRow]) -> String {
    let base = abi_section_json();
    let head = base
        .strip_suffix('}')
        .expect("abi_section_json is one JSON object");
    let str_layout = if rows.iter().any(ExportRow::has_str) {
        format!(",\"str_layout\":{}", json_str(STR_LAYOUT_VERSION))
    } else {
        String::new()
    };
    let rows = rows.iter().map(ExportRow::to_json).collect::<Vec<_>>();
    format!("{head}{str_layout},\"exports\":[{}]}}", rows.join(","))
}

impl ExportRow {
    /// A.4 R-A4-13: the row has a `str` param or a `str` / `str | None` return. A.4 A4-E: a batch row's str LANE
    /// (`str`, `str | None`, `str | nan`, `str | NA`, a K2 field `row[<key>]: str ...`) counts too -- the module
    /// reads a `utf8` lane.
    pub fn has_str(&self) -> bool {
        if self.kind == "batch" {
            let lane_is_str = |s: &str| {
                let lane = s.rsplit_once("]: ").map_or(s, |(_, l)| l);
                crate::engine::Lane::parse(lane)
                    .is_ok_and(|l| l.scalar == crate::engine::Scalar::Str)
            };
            return self.params.iter().any(|p| lane_is_str(p)) || lane_is_str(&self.returns);
        }
        self.params.iter().any(|p| p == "str")
            || self.returns == "str"
            || self.returns == "str | None"
    }
}

// #585: the module's custom exception classes travel IN the module (one authority every host reads).

/// CPython 3.14.7 `X.__mro__` (as names) of every builtin a WASM user exception class may derive from
/// (`wasm_analysis::WASM_BUILTIN_EXCEPTIONS` + the str kernels' `AttributeError`). Pinned to the oracle by
/// introspection (`tests/pythscribe/test_custom_exc_585.py::test_585_builtin_mro_table_is_cpythons`).
pub const BUILTIN_EXCEPTION_MRO: &[(&str, &[&str])] = &[
    (
        "ValueError",
        &["ValueError", "Exception", "BaseException", "object"],
    ),
    (
        "TypeError",
        &["TypeError", "Exception", "BaseException", "object"],
    ),
    (
        "IndexError",
        &[
            "IndexError",
            "LookupError",
            "Exception",
            "BaseException",
            "object",
        ],
    ),
    (
        "KeyError",
        &[
            "KeyError",
            "LookupError",
            "Exception",
            "BaseException",
            "object",
        ],
    ),
    (
        "ZeroDivisionError",
        &[
            "ZeroDivisionError",
            "ArithmeticError",
            "Exception",
            "BaseException",
            "object",
        ],
    ),
    (
        "AssertionError",
        &["AssertionError", "Exception", "BaseException", "object"],
    ),
    (
        "RuntimeError",
        &["RuntimeError", "Exception", "BaseException", "object"],
    ),
    ("Exception", &["Exception", "BaseException", "object"]),
    (
        "OverflowError",
        &[
            "OverflowError",
            "ArithmeticError",
            "Exception",
            "BaseException",
            "object",
        ],
    ),
    (
        "AttributeError",
        &["AttributeError", "Exception", "BaseException", "object"],
    ),
];

/// One row of the section's `exceptions` field: a user exception class of the module, the status code its
/// `raise` sets (emit.rs Step 5) and its CPython `__mro__` names (`Objects/typeobject.c:mro_implementation`
/// for single inheritance: the class, then its base's MRO).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExceptionRow {
    pub code: i32,
    pub name: String,
    pub mro: Vec<String>,
    /// #585 round 5: `"live": true` -- the module text does not fix the class a raise of this name makes
    /// (`pyths_hir::exc_closed_rows`); a host without the module's namespace refuses an escaping raise of it.
    /// Absent (false) for a closed row: such a module's section is byte-unchanged.
    pub live: bool,
}

impl ExceptionRow {
    fn to_json(&self) -> String {
        let mro = self.mro.iter().map(|n| json_string(n)).collect::<Vec<_>>();
        format!(
            "{{\"code\":{},\"name\":{},\"mro\":[{}]{}}}",
            self.code,
            json_string(&self.name),
            mro.join(","),
            if self.live { ",\"live\":true" } else { "" }
        )
    }
}

/// THE rows of a module's custom exception classes, in code order, from the emitter's two maps (class ->
/// code, class -> its first base). Every chain ends at a builtin of [`BUILTIN_EXCEPTION_MRO`]
/// (`class_registry` admits a class only when its base is a builtin or an EARLIER class); a chain that does not
/// is a compiler bug and panics (never a guessed MRO).
pub fn exception_rows(
    codes: &std::collections::BTreeMap<String, i32>,
    bases: &std::collections::BTreeMap<String, String>,
    user_based: &std::collections::BTreeSet<String>,
) -> Vec<ExceptionRow> {
    // #585 round 2: the chain is walked by IDENTITY (`user_based`: the classes whose base is an earlier USER class,
    // `class_registry`'s `base_is_user`), never by trying the builtins first: `class Exception(Exception)` is a user
    // class whose base is the builtin, and `class E(Exception)` after it derives from the USER class.
    let mut rows: Vec<ExceptionRow> = codes
        .iter()
        .map(|(name, &code)| {
            let mut mro = vec![name.clone()];
            let mut cur = name;
            let mut hops = 0usize;
            loop {
                let base = bases
                    .get(cur)
                    .unwrap_or_else(|| panic!("exception_rows: `{cur}` has no recorded base"));
                if !user_based.contains(cur) {
                    let (_, tail) = BUILTIN_EXCEPTION_MRO
                        .iter()
                        .find(|(b, _)| b == base)
                        .unwrap_or_else(|| {
                            panic!(
                                "exception_rows: `{name}`'s base chain reaches `{base}`, neither a registered class nor a builtin"
                            )
                        });
                    mro.extend(tail.iter().map(|s| (*s).to_string()));
                    break;
                }
                assert!(
                    codes.contains_key(base) && hops <= codes.len(),
                    "exception_rows: `{name}`'s base chain reaches `{base}`, neither a registered class nor a builtin"
                );
                mro.push(base.clone());
                cur = base;
                hops += 1;
            }
            ExceptionRow {
                code,
                name: name.clone(),
                mro,
                live: false,
            }
        })
        .collect();
    rows.sort_by_key(|r| r.code);
    rows
}

/// `,"exceptions":[row,...]` for a module with custom exception classes, else "" (every other module's
/// section is byte-unchanged).
fn exceptions_field(excs: &[ExceptionRow]) -> String {
    if excs.is_empty() {
        return String::new();
    }
    let rows = excs.iter().map(ExceptionRow::to_json).collect::<Vec<_>>();
    format!(",\"exceptions\":[{}]", rows.join(","))
}

/// [`abi_section_json_with`] plus the module's `exceptions` field (#585), placed right before `exports`
/// (which stays the LAST field).
pub fn abi_section_json_with_exceptions(rows: &[ExportRow], excs: &[ExceptionRow]) -> String {
    let base = abi_section_json_with(rows);
    splice_exceptions(base, excs)
}

/// [`engine_section_json`] plus the module's `exceptions` field (#585), right before `exports`.
pub fn engine_section_json_with_exceptions(rows: &[ExportRow], excs: &[ExceptionRow]) -> String {
    splice_exceptions(engine_section_json(rows), excs)
}

/// #585 round 7 (R7-1): the exported immutable i32 global holding the address of the module's note region, in a module
/// with `exception_uses` (`emit.rs::emit_exc_note` writes it; the bound pip host reads it; every other host ignores it).
/// The region, R = the module's user rows: `[pending: u8, 3 pad][n: i32][log: i32 x R][seen: u8 x R]`. A run that
/// reads user class `code` (a raise, or a handler evaluating its type) appends slot `code - 100` once (`seen`), and
/// sets `pending`; the host reads `pending`, then the `n` logged slots, and clears what it read.
pub const EXC_NOTES_GLOBAL_EXPORT: &str = "__exc_notes";
pub const EXC_NOTES_PENDING_OFFSET: u32 = 0;
pub const EXC_NOTES_N_OFFSET: u32 = 4;
pub const EXC_NOTES_LOG_OFFSET: u32 = 8;

/// The `seen` bytes' offset in the note region of a module with `rows` user rows.
pub const fn exc_notes_seen_offset(rows: u32) -> u32 {
    EXC_NOTES_LOG_OFFSET + 4 * rows
}

/// The note region's size in bytes (before the 8-byte rounding of the static end).
pub const fn exc_notes_size(rows: u32) -> u32 {
    exc_notes_seen_offset(rows) + rows
}

/// #585 round 6 (R6-4), round 7 (R7-1): `section` plus `,"exception_uses":{"<export>":[code,...],...}` right before
/// `exports` (an export whose reachable code names a user class in a raise or a handler, mapped to those codes: the
/// exports whose run can note a class; the bound pip host reads the note region after a call of one). Absent when
/// empty: every other section is byte-unchanged. Hosts without the module's namespace ignore it.
pub fn with_exception_uses(
    section: String,
    uses: &std::collections::BTreeMap<String, Vec<i32>>,
) -> String {
    if uses.is_empty() {
        return section;
    }
    let body = uses
        .iter()
        .map(|(k, v)| {
            let codes = v.iter().map(|c| c.to_string()).collect::<Vec<_>>();
            format!("{}:[{}]", json_string(k), codes.join(","))
        })
        .collect::<Vec<_>>();
    let at = section
        .rfind(",\"exports\":[")
        .expect("a tabled section carries `exports`");
    format!(
        "{},\"exception_uses\":{{{}}}{}",
        &section[..at],
        body.join(","),
        &section[at..]
    )
}

fn splice_exceptions(section: String, excs: &[ExceptionRow]) -> String {
    let field = exceptions_field(excs);
    if field.is_empty() {
        return section;
    }
    let at = section
        .rfind(",\"exports\":[")
        .expect("a tabled section carries `exports`");
    format!("{}{}{}", &section[..at], field, &section[at..])
}

/// Spine M3 (M3.2): the `pyths.abi` payload of an ENGINE module — the contract form with
/// `,"arrow_layout":<ARROW_LAYOUT_VERSION>` (required iff the module exports a `__pyths_batch_*` entry)
/// and then the `exports` rows LAST. Scalar modules never carry the field ([`abi_section_json_with`]
/// is unchanged, so every committed artifact stays byte-identical).
pub fn engine_section_json(rows: &[ExportRow]) -> String {
    let base = abi_section_json();
    let head = base
        .strip_suffix('}')
        .expect("abi_section_json is one JSON object");
    // A.4 A4-E (R-A4-13): a module that reads a `utf8` lane records the str layout (a numeric engine module's
    // section is byte-unchanged)
    let str_layout = if rows.iter().any(ExportRow::has_str) {
        format!(",\"str_layout\":{}", json_str(STR_LAYOUT_VERSION))
    } else {
        String::new()
    };
    let rows = rows.iter().map(ExportRow::to_json).collect::<Vec<_>>();
    format!(
        "{head},\"arrow_layout\":{}{str_layout},\"exports\":[{}]}}",
        json_str(ARROW_LAYOUT_VERSION),
        rows.join(",")
    )
}

impl ExportRow {
    /// Spine M3: THE row of a K1 batch entry `__pyths_batch_<fn>`. `params` / `returns` are the lane
    /// spellings of the closed batch grammar (`plans/PLAN_spine_M3.md` §1.3: `float`, `float | None`,
    /// `bool | NA`, ...); a batch entry takes no caller buffer (R-A2-12), so `mutates` is `[]`, and it is
    /// never frozen (the G-B1 constant-`false` column; engine data never crosses as `Array[...]`, IC-4).
    pub fn batch(
        name: &str,
        kernel: &'static str,
        params: Vec<String>,
        returns: String,
    ) -> ExportRow {
        assert!(
            name.starts_with(crate::engine::BATCH_PREFIX),
            "ExportRow::batch: `{name}` is not a batch entry name"
        );
        assert!(
            kernel == "K1" || kernel == "K2",
            "ExportRow::batch: kernel {kernel:?} is neither K1 nor K2"
        );
        ExportRow {
            name: name.to_string(),
            kind: "batch",
            kernel,
            params,
            returns,
            mutates: Vec::new(),
            mutates_reason: None,
            frozen: false,
        }
    }
}

/// The §1.2 analysis of one kernel `def`. The shipped binary calls the default-only
/// `pyths_hir::analyse_list_params`; a `test-faults` build goes through the ONE feature-gated
/// adapter, which passes the active mutates fault DOWN as data (plan §5 "Mutant delivery").
fn analyse_kernel(
    params: &[pyths_syntax::ast::Param],
    body: &[pyths_syntax::ast::Stmt],
    analysis: &pyths_hir::WasmAnalysis,
) -> pyths_hir::ListParamAnalysis {
    #[cfg(feature = "test-faults")]
    return crate::test_faults::analyse_list_params(params, body, &analysis.shadow_bindings);
    #[cfg(not(feature = "test-faults"))]
    return pyths_hir::analyse_list_params(params, body, &analysis.shadow_bindings);
}

/// The `exports` rows of the module `emit_module` lowers from `analysis`: one row per admitted
/// function, in EXPORT order (`stmt_index`, the export section's order). A pure function of the
/// same `WasmAnalysis` the emitter and `cert::certificate_from_analysis` read.
pub fn rows_of(
    module: &pyths_syntax::ast::Module,
    analysis: &pyths_hir::WasmAnalysis,
) -> Vec<ExportRow> {
    let mut funcs: Vec<&pyths_hir::WasmFuncInfo> = analysis.eligible.values().collect();
    funcs.sort_by_key(|f| f.stmt_index);
    funcs
        .into_iter()
        .map(|info| {
            let pyths_syntax::ast::StmtKind::FuncDef { params, body, .. } =
                &module.body[info.stmt_index].kind
            else {
                panic!(
                    "rows_of: `{}` (stmt {}) is not a def",
                    info.name, info.stmt_index
                )
            };
            ExportRow::new(
                &info.name,
                &info.params,
                &info.return_type,
                &analyse_kernel(params, body, analysis),
            )
        })
        .collect()
}

/// Spine M3: the `exports` rows of an ENGINE module, in export order — the target's own `kind: scalar`
/// row (only when the plan exports it: every lane plain) and then the batch row. The engine helpers are
/// internal (never exported, never rowed).
pub fn engine_rows(
    module: &pyths_syntax::ast::Module,
    analysis: &pyths_hir::WasmAnalysis,
    plan: &crate::engine::EnginePlan,
) -> Vec<ExportRow> {
    let mut rows = Vec::new();
    if plan.export_scalar {
        if let Some(info) = analysis.eligible.get(&plan.target) {
            let pyths_syntax::ast::StmtKind::FuncDef { params, body, .. } =
                &module.body[info.stmt_index].kind
            else {
                panic!("engine_rows: `{}` is not a def", info.name)
            };
            rows.push(ExportRow::new(
                &info.name,
                &info.params,
                &info.return_type,
                &analyse_kernel(params, body, analysis),
            ));
        }
    }
    rows.push(ExportRow::batch(
        &plan.batch_name,
        plan.kernel.name(),
        plan.row_params(),
        plan.ret.spelling(),
    ));
    rows
}

/// The `pyths.abi` payload `emit.rs` writes into the module lowered from `analysis` (the ONE
/// section site). Test-faults builds only: `abi_rows_dropped` writes the rows-less contract form
/// (the M-B negative control: the golden and the pip "engine module is tabled" leg go RED).
pub fn module_section_json(
    module: &pyths_syntax::ast::Module,
    analysis: &pyths_hir::WasmAnalysis,
    excs: &[ExceptionRow],
) -> String {
    #[cfg(feature = "test-faults")]
    if crate::test_faults::active().as_deref() == Some("abi_rows_dropped") {
        return abi_section_json();
    }
    abi_section_json_with_exceptions(&rows_of(module, analysis), excs)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// (codes, bases, user-based): a base that names another row is a USER base (the registry's identity).
    fn exc_maps(
        rows: &[(&str, i32, &str)],
    ) -> (
        BTreeMap<String, i32>,
        BTreeMap<String, String>,
        std::collections::BTreeSet<String>,
    ) {
        let codes = rows
            .iter()
            .map(|(n, c, _)| ((*n).to_string(), *c))
            .collect();
        let bases = rows
            .iter()
            .map(|(n, _, b)| ((*n).to_string(), (*b).to_string()))
            .collect();
        let user = rows
            .iter()
            .filter(|(_, _, b)| rows.iter().any(|(m, _, _)| m == b))
            .map(|(n, _, _)| (*n).to_string())
            .collect();
        (codes, bases, user)
    }

    /// #585 round 2: a user class shadowing a builtin name (`class Exception(Exception)`) derives from the BUILTIN
    /// (identity, not a name lookup that finds the row itself), and a class defined after it derives from the USER
    /// class: `[E, Exception, Exception, BaseException, object]`.
    #[test]
    fn exception_rows_shadowing_a_builtin_name() {
        let codes: BTreeMap<String, i32> =
            [("Exception".to_string(), 100), ("E".to_string(), 101)].into();
        let bases: BTreeMap<String, String> = [
            ("Exception".to_string(), "Exception".to_string()),
            ("E".to_string(), "Exception".to_string()),
        ]
        .into();
        let user: std::collections::BTreeSet<String> = ["E".to_string()].into();
        let rows = exception_rows(&codes, &bases, &user);
        assert_eq!(
            rows[0].mro,
            ["Exception", "Exception", "BaseException", "object"]
        );
        assert_eq!(
            rows[1].mro,
            ["E", "Exception", "Exception", "BaseException", "object"]
        );
    }
    use std::collections::BTreeMap;

    /// #585: a chain of user classes gets CPython's single-inheritance MRO (`[C] + base.__mro__`), rows in code
    /// order, and the field sits right before `exports` (still LAST).
    #[test]
    fn exception_rows_follow_the_class_chain() {
        let (codes, bases, user) = exc_maps(&[("G", 101, "E"), ("E", 100, "IndexError")]);
        let rows = exception_rows(&codes, &bases, &user);
        assert_eq!(rows.len(), 2);
        assert_eq!((rows[0].code, rows[0].name.as_str()), (100, "E"));
        assert_eq!(
            rows[1].mro,
            [
                "G",
                "E",
                "IndexError",
                "LookupError",
                "Exception",
                "BaseException",
                "object"
            ]
        );
        let j = abi_section_json_with_exceptions(&[], &rows);
        let at_exc = j.find(",\"exceptions\":[").expect("exceptions field");
        assert!(
            at_exc < j.find(",\"exports\":[").expect("exports") && j.ends_with("\"exports\":[]}"),
            "{j}"
        );
        assert!(
            j.contains("{\"code\":100,\"name\":\"E\",\"mro\":[\"E\",\"IndexError\","),
            "{j}"
        );
    }

    /// #585 round 4 (mutant `rs-engine-*`): an ENGINE module's section carries EVERY exception row (first, middle,
    /// last), right before `exports`; with none it is byte-identical to [`engine_section_json`].
    #[test]
    fn engine_section_carries_every_exception_row() {
        let (codes, bases, user) = exc_maps(&[
            ("E", 100, "ValueError"),
            ("F", 101, "E"),
            ("G", 102, "KeyError"),
        ]);
        let rows = exception_rows(&codes, &bases, &user);
        let j = engine_section_json_with_exceptions(&[], &rows);
        for (code, name) in [(100, "E"), (101, "F"), (102, "G")] {
            assert!(
                j.contains(&format!("{{\"code\":{code},\"name\":\"{name}\",\"mro\":[")),
                "row {name} missing: {j}"
            );
        }
        let at_exc = j.find(",\"exceptions\":[").expect("exceptions field");
        assert!(at_exc < j.find(",\"exports\":[").expect("exports"), "{j}");
        assert!(j.contains(",\"arrow_layout\":"), "{j}");
        assert_eq!(
            engine_section_json_with_exceptions(&[], &[]),
            engine_section_json(&[])
        );
    }

    /// No user class: the section is byte-identical to the pre-#585 form (no field).
    #[test]
    fn exception_rows_absent_leaves_the_section_unchanged() {
        assert_eq!(
            abi_section_json_with_exceptions(&[], &[]),
            abi_section_json_with(&[])
        );
    }

    /// Paired control: a chain that reaches neither a registered class nor a known builtin is a compiler bug and
    /// panics (never a guessed MRO).
    #[test]
    #[should_panic(expected = "neither a registered class nor a builtin")]
    fn exception_rows_refuse_an_unknown_base() {
        let (codes, bases, user) = exc_maps(&[("E", 100, "LookupError")]);
        exception_rows(&codes, &bases, &user);
    }

    /// A layout-string change WITHOUT a new history row fails here (the rule).
    #[test]
    fn abi_history_last_row_is_current() {
        let last = ABI_HISTORY.last().expect("ABI_HISTORY is never empty");
        assert_eq!(
            *last,
            (PYTHS_ABI_MAJOR, LIST_LAYOUT_VERSION, ARRAY_LAYOUT_VERSION),
            "ABI_HISTORY's last row must equal the current constants: a layout string may \
             change ONLY together with a NEW row carrying a NEW major"
        );
    }

    /// A.4 R-A4-13 (V-A4-5 history-unappended): the str ledger's last row is the current label.
    fn str_history_problems(history: &[(u32, &str)], current: &str) -> Vec<String> {
        let mut p = Vec::new();
        if history.last().map(|r| r.1) != Some(current) {
            p.push(format!(
                "STR_HISTORY's last row is not the current label {current:?}"
            ));
        }
        for w in history.windows(2) {
            if w[0].0 >= w[1].0 || w[0].1 == w[1].1 {
                p.push(format!(
                    "STR_HISTORY rows must be appended with a new generation: {w:?}"
                ));
            }
        }
        p
    }

    #[test]
    fn str_history_last_row_is_current() {
        assert_eq!(
            str_history_problems(STR_HISTORY, STR_LAYOUT_VERSION),
            Vec::<String>::new()
        );
        assert_eq!(
            STR_HISTORY[0],
            (1, "pyths-0.2.10-str-v1"),
            "the v1 row is immutable history"
        );
    }

    /// PAIRED CONTROL (history-unappended): a label bump without a new ledger row is RED.
    #[test]
    fn control_str_label_without_a_ledger_row_is_red() {
        assert!(!str_history_problems(STR_HISTORY, "pyths-0.2.11-str-v2").is_empty());
        assert!(!str_history_problems(&[(1, "a"), (1, "b")], "b").is_empty());
    }

    /// A numeric module's section carries no `str_layout`; a str-signature module's does, before
    /// `exports` (R-A4-13, R-A4-55).
    #[test]
    fn str_layout_is_present_iff_a_row_has_a_str() {
        let num = pyths_parser::parse("def f(x: int) -> int:\n    return x\n").unwrap();
        let j = module_section_json(&num, &pyths_hir::analyze_module(&num), &[]);
        assert!(!j.contains("str_layout"), "{j}");
        let st = pyths_parser::parse("@wasm\ndef f(word: str) -> str:\n    return word\n").unwrap();
        let j = module_section_json(&st, &pyths_hir::analyze_module(&st), &[]);
        let at = j
            .find(&format!("\"str_layout\":\"{STR_LAYOUT_VERSION}\""))
            .expect("str_layout");
        assert!(at < j.find("\"exports\":").unwrap(), "{j}");
        let v: serde_json::Value = serde_json::from_str(&j).unwrap();
        assert_eq!(v["exports"][0]["params"][0], "str");
        assert_eq!(v["exports"][0]["returns"], "str");
    }

    /// Editing the shipped v1 row in place (instead of appending) fails here.
    #[test]
    fn abi_history_first_row_is_the_v1_contract() {
        assert_eq!(
            ABI_HISTORY[0],
            (1, "pyths-0.2.4-list-v1", "pyths-0.2.5-array-v2"),
            "the v1 row is immutable history"
        );
    }

    #[test]
    fn abi_history_majors_strictly_increase_and_rows_are_distinct() {
        for w in ABI_HISTORY.windows(2) {
            assert!(w[0].0 < w[1].0, "majors must strictly increase: {:?}", w);
            assert!(
                (w[0].1, w[0].2) != (w[1].1, w[1].2),
                "a new major must change at least one layout label: {:?}",
                w
            );
        }
    }

    #[test]
    fn labels_are_plain_ascii() {
        for s in [LIST_LAYOUT_VERSION, ARRAY_LAYOUT_VERSION, COMPILER_VERSION] {
            assert!(
                s.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'-' || b == b'_'),
                "{s:?}"
            );
        }
    }

    #[test]
    fn section_json_has_every_field_in_order() {
        // spine 2.7a M-B: the shipped form `abi_section_json_with(rows)` — `exports` LAST, and every
        // row's fields in EXPORT_ROW_FIELDS order
        let src = "def bump(xs: list[int], k: int) -> None:
    xs[0] += k
";
        let module = pyths_parser::parse(src).expect("parse");
        let rows = rows_of(&module, &pyths_hir::analyze_module(&module));
        assert_eq!(rows.len(), 1);
        let j = abi_section_json_with(&rows);
        let keys = [
            "\"abi\":",
            "\"list_layout\":",
            "\"array_layout\":",
            "\"compiler\":",
            "\"history\":",
            "\"exports\":",
        ];
        let mut last = None;
        for k in keys {
            let pos = j.find(k).unwrap_or_else(|| panic!("{k} missing from {j}"));
            assert!(last.is_none_or(|l| pos > l), "{k} out of order in {j}");
            last = Some(pos);
        }
        assert!(j.contains(&format!("\"abi\":{PYTHS_ABI_MAJOR},")));
        assert!(j.contains(&format!("\"list_layout\":\"{LIST_LAYOUT_VERSION}\"")));
        assert!(j.contains(&format!("\"array_layout\":\"{ARRAY_LAYOUT_VERSION}\"")));
        assert!(j.contains(&format!("\"compiler\":\"{COMPILER_VERSION}\"")));
        // `exports` is the LAST field: the object closes right after its array
        assert!(
            j.ends_with("]}")
                && j.rfind("\"exports\":[").unwrap() > j.rfind("\"history\":").unwrap()
        );
        let row = &j[j.find("\"exports\":[").unwrap()..];
        let mut last = None;
        for f in EXPORT_ROW_FIELDS {
            let pos = row
                .find(&format!("\"{f}\":"))
                .unwrap_or_else(|| panic!("row field {f} missing from {row}"));
            assert!(
                last.is_none_or(|l| pos > l),
                "row field {f} out of order in {row}"
            );
            last = Some(pos);
        }
        assert!(row.contains(r#""params":["list[int]","int"],"returns":"None","mutates":[0],"mutates_reason":null,"frozen":false,"numrepr":null}"#), "{row}");
        // the rows-less contract form is distinguishable: no `exports` field at all
        assert!(!abi_section_json().contains("\"exports\""));
        // and both parse as ONE JSON object
        let v: serde_json::Value = serde_json::from_str(&j).unwrap();
        assert_eq!(v["exports"][0]["name"], "bump");
    }

    #[test]
    fn json_string_matches_serde_json() {
        let mut cases: Vec<String> = [
            "",
            "plain",
            "a\"b",
            "back\\slash",
            "nl\nnl",
            "tab\t",
            "cr\r",
            "\u{08}\u{0c}",
            "\u{01}\u{1f}",
            "\u{7f}",
            "é ü 漢 🙂",
            "Alias: list parameter `out` escapes (it flows into a value)",
        ]
        .iter()
        .map(|s| s.to_string())
        .collect();
        cases.push((0u32..0x80).filter_map(char::from_u32).collect());
        for c in &cases {
            assert_eq!(json_string(c), serde_json::to_string(c).unwrap(), "{c:?}");
        }
        // and the paired negative: an UNescaped quote is not valid JSON
        assert!(serde_json::from_str::<String>("\"a\"b\"").is_err());
    }

    #[test]
    fn section_bytes_roundtrip_through_the_reader() {
        let mut m = b"\0asm\x01\0\0\0".to_vec();
        assert!(read_abi_sections(&m).is_empty());
        m.extend_from_slice(&abi_section_bytes());
        let secs = read_abi_sections(&m);
        assert_eq!(secs.len(), 1);
        assert_eq!(secs[0], abi_section_json().as_bytes());
        // a second copy reads back as TWO (the ambiguity `tests/abi_section.rs::has_current_abi_contract`
        // refuses) and a module without the section as none
        let mut two = m.clone();
        two.extend_from_slice(&abi_section_bytes());
        assert_eq!(read_abi_sections(&two).len(), 2);
        assert!(read_abi_sections(b"\0asm\x01\0\0\0").is_empty());
        // the encoded section must not break a validator
        wasmparser::validate(&m).expect("a module with only the abi section validates");
    }
}
