//! `prod-exec` — the TEST-ONLY region-evidence instrumentation of the WASM emitter
//! (spec 29-09-26 WASM production gate, G1: P1/P4/V7). NEVER shipped: the whole
//! module is behind the `prod-exec` cargo feature, the release `pyths` has no such
//! feature, and `tools/prod_exec/artifact_scan.py` goes RED on any artifact that
//! carries the marker strings below.
//!
//! What it does, by construction (not by hand placement):
//!
//! * **Probes at every instruction push.** `emit::Function::instruction` is the ONE
//!   instruction sink of the emitter and is `#[track_caller]`: every push knows the
//!   SOURCE LOCATION (file:line:col) of the emitter code that wrote the instruction.
//!   In this build it first writes a zero-width counter probe
//!   (`global.get g; i32.const 1; i32.add; global.set g`) keyed by that location
//!   into the SAME function at the SAME position, so the probe executes exactly when
//!   the emitted instruction executes. The join to the compiler-derived region set
//!   (`-C instrument-coverage` mapping of the emitter crate) is done by
//!   `tools/prod_exec/evidence.py`: a probe credits the innermost code region that
//!   contains its location and every enclosing region of the same Rust function.
//! * **Probes at every emitted ARM.** After `if` (then-arm), `else`, `block`/`loop`
//!   (body) and `br_if` (fall-through) a second probe keyed `(location, arm)` is
//!   written, so a region that emits runtime branches in straight-line Rust has one
//!   evidence unit per emitted arm (P4).
//! * **No probe in dead code.** A structured-reachability tracker (labels, `br`
//!   targets, `else`/`end` fall-through) skips probes at unreachable positions, so
//!   an unreachable probe can never be a permanently-RED unit.
//! * **Per-call counters.** Every probe is a mutable i32 global exported as
//!   `__pe<N>`; the direct lane (`run_wasm_direct.mjs`, `WASM_NET_PROBES=1`) zeroes
//!   them before each call and reads them after, so warm-up calls never count.
//!   The map `N -> (file, line, col, arm)` travels in the custom section
//!   [`SECTION_NAME`] of the instrumented module itself.
//! * **Per-function compile-time attribution** (`prod-exec-cov`, built with
//!   `RUSTFLAGS=-C instrument-coverage`): [`profile_checkpoint`] dumps and resets
//!   the LLVM counters after each function's emission, so a NON-emitting region
//!   (admission / typing / a no-op arm) is attributed to the function whose
//!   emission executed it, and is evidenced only if that function had a compared
//!   call that ran (P4, second channel).
//! * **Strip-equality** ([`strip`]): removes the probes, the probe globals, their
//!   exports and the custom section, and closes the probe range in the global index
//!   space (a global a later pass appends, e.g. the CORE-MATH `__crm_sp`, sits after
//!   the probes); the result must be byte-identical to the SHIPPED build's module (P3).
//!   A `cfg`-gated emission difference is RED there.

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::panic::Location;

/// Name of the custom section carrying the probe map. Marker string #1 of the V7 scan.
pub const SECTION_NAME: &str = "pyths.prod-exec";
/// Export-name prefix of the probe globals (`__pe0`, `__pe1`, …). Marker string #2.
pub const EXPORT_PREFIX: &str = "__pe";

/// Which evidence unit of the pushing region a probe stands for.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum Arm {
    /// The region's own entry: the instruction it pushed is about to execute.
    Site,
    /// The then-arm of an emitted `if`.
    Then,
    /// The else-arm of an emitted `if`.
    Else,
    /// The body of an emitted `block` / `loop`.
    Body,
    /// The fall-through of an emitted `br_if`.
    Fallthrough,
}

impl Arm {
    pub fn as_str(self) -> &'static str {
        match self {
            Arm::Site => "site",
            Arm::Then => "then",
            Arm::Else => "else",
            Arm::Body => "body",
            Arm::Fallthrough => "fallthrough",
        }
    }
}

/// Kind of an open structured label, for the reachability tracker in `emit::Function`.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum LabelKind {
    Block,
    Loop,
    If,
}

/// One open label of the function being emitted (the reachability tracker's state).
#[derive(Clone, Debug)]
pub struct Label {
    pub kind: LabelKind,
    /// Was the position already dead when this label opened? (Then everything inside,
    /// and the code after its `end`, is dead too.)
    pub dead_at_open: bool,
    /// Has a `br` / `br_if` / `br_table` inside targeted this label? (For `block` and
    /// `if` that makes the code after `end` reachable; for `loop` it does not.)
    pub targeted: bool,
    /// `if` only: did the then-arm fall through to `else`?
    pub then_fell_through: bool,
}

impl Label {
    pub fn new(kind: LabelKind, dead_at_open: bool) -> Self {
        Label {
            kind,
            dead_at_open,
            targeted: false,
            then_fell_through: false,
        }
    }
}

/// A probe's identity: the emitter source location that pushed the instruction, and
/// the arm. Collision-free by construction: two different pushes at the same
/// (file, line, col) ARE the same source region (same call expression).
#[derive(Clone, PartialEq, Eq, Hash, Debug)]
pub struct ProbeKey {
    pub file: String,
    pub line: u32,
    pub col: u32,
    pub arm: Arm,
}

/// The probe table of ONE `emit_module` call.
#[derive(Debug, Default)]
pub struct Registry {
    base: u32,
    keys: Vec<ProbeKey>,
    index: HashMap<ProbeKey, u32>,
}

impl Registry {
    /// Index of the first probe global (the globals the shipped emitter declares
    /// come first; probes are appended after them so no EMITTER index moves; a global
    /// a later pass appends lands after the probes, and [`strip`] closes the gap).
    pub fn base(&self) -> u32 {
        self.base
    }
    pub fn len(&self) -> usize {
        self.keys.len()
    }
    pub fn is_empty(&self) -> bool {
        self.keys.is_empty()
    }
    pub fn keys(&self) -> &[ProbeKey] {
        &self.keys
    }
    /// The custom-section payload: `{"base":B,"probes":[["file",line,col,"arm"],…]}`.
    pub fn section_json(&self) -> String {
        let probes: Vec<String> = self
            .keys
            .iter()
            .map(|k| {
                format!(
                    "[\"{}\",{},{},\"{}\"]",
                    k.file.replace('\\', "/"),
                    k.line,
                    k.col,
                    k.arm.as_str()
                )
            })
            .collect();
        format!(
            "{{\"base\":{},\"probes\":[{}]}}",
            self.base,
            probes.join(",")
        )
    }
}

thread_local! {
    static REGISTRY: RefCell<Option<Registry>> = const { RefCell::new(None) };
    /// Runtime switch: `false` makes the instrumented build emit exactly the shipped
    /// bytes (the in-crate strip-equality control compares `strip(on) == off`).
    static ENABLED: Cell<bool> = const { Cell::new(true) };
    static PROFILE_SEQ: Cell<u32> = const { Cell::new(0) };
}

/// Open the probe table for one module emission; probe globals start at `base_global`.
/// A no-op while probes are switched off, so the disabled emission carries no probe
/// map either (it IS the shipped bytes).
pub fn begin_module(base_global: u32) {
    if !enabled() {
        return;
    }
    REGISTRY.with(|r| {
        *r.borrow_mut() = Some(Registry {
            base: base_global,
            ..Default::default()
        })
    });
}

/// Close the probe table and hand it back (`None` if none was open).
pub fn end_module() -> Option<Registry> {
    REGISTRY.with(|r| r.borrow_mut().take())
}

/// Turn probe emission on/off at runtime (default on). Off = the shipped bytes.
pub fn set_enabled(on: bool) {
    ENABLED.with(|e| e.set(on));
}

pub fn enabled() -> bool {
    ENABLED.with(|e| e.get())
}

/// Workspace-relative, forward-slash spelling of a `Location::file()`.
pub fn normalize_file(path: &str) -> String {
    let p = path.replace('\\', "/");
    match p.find("crates/") {
        Some(i) => p[i..].to_string(),
        None => p,
    }
}

/// Whether probes are on and a module's probe table is open (`probe_index` then interns).
pub(crate) fn probe_open() -> bool {
    enabled() && REGISTRY.with(|r| r.borrow().is_some())
}

/// The global `begin_module` allocates, after every emitter global, to the probe for
/// `(loc, arm)`, interning it. Called only while `probe_open()`.
pub(crate) fn probe_index(loc: &Location<'_>, arm: Arm) -> u32 {
    probe_global(loc, arm).expect("a probe table is open")
}

/// The global index of the probe for `(loc, arm)`, interning it; `None` when no
/// module is open or probes are switched off (the caller then writes nothing).
pub(crate) fn probe_global(loc: &Location<'_>, arm: Arm) -> Option<u32> {
    if !enabled() {
        return None;
    }
    REGISTRY.with(|r| {
        let mut r = r.borrow_mut();
        let reg = r.as_mut()?;
        let key = ProbeKey {
            file: normalize_file(loc.file()),
            line: loc.line(),
            col: loc.column(),
            arm,
        };
        if let Some(&g) = reg.index.get(&key) {
            return Some(g);
        }
        let g = reg.base + reg.keys.len() as u32;
        reg.keys.push(key.clone());
        reg.index.insert(key, g);
        Some(g)
    })
}

/// Export name of probe ordinal `n`.
pub fn export_name(n: usize) -> String {
    format!("{EXPORT_PREFIX}{n}")
}

/// Is `name` a probe export (`__pe<digits>`)?
pub fn is_probe_export(name: &str) -> bool {
    name.strip_prefix(EXPORT_PREFIX)
        .is_some_and(|d| !d.is_empty() && d.bytes().all(|b| b.is_ascii_digit()))
}

// ---------------------------------------------------------------------------------
// Per-function LLVM profile checkpoints (channel B of P4). Only meaningful in a
// `-C instrument-coverage` build (`prod-exec-cov`); a no-op otherwise, and a no-op
// unless `PYTHS_PROD_EXEC_PROFILE_DIR` is set.
// ---------------------------------------------------------------------------------

#[cfg(feature = "prod-exec-cov")]
extern "C" {
    fn __llvm_profile_write_file() -> i32;
    fn __llvm_profile_set_filename(name: *const std::os::raw::c_char);
    fn __llvm_profile_reset_counters();
}

/// Dump the LLVM coverage counters accumulated since the previous checkpoint into
/// `<PYTHS_PROD_EXEC_PROFILE_DIR>/<seq>.<tag>.profraw` and reset them, so the regions
/// executed while emitting `tag` (a function name, or a `__module_*__` phase) are
/// attributed to `tag`. The runtime's exit-time dump goes to a `__tail__` file.
#[allow(unused_variables)]
pub fn profile_checkpoint(tag: &str) {
    #[cfg(feature = "prod-exec-cov")]
    {
        let Ok(dir) = std::env::var("PYTHS_PROD_EXEC_PROFILE_DIR") else {
            return;
        };
        let seq = PROFILE_SEQ.with(|s| {
            let v = s.get();
            s.set(v + 2);
            v
        });
        let safe: String = tag
            .chars()
            .map(|c| {
                if c.is_ascii_alphanumeric() || c == '_' {
                    c
                } else {
                    '-'
                }
            })
            .collect();
        // The runtime keeps a POINTER to the pattern (it does not copy it): leak it.
        let own = std::ffi::CString::new(format!("{dir}/{seq:05}.{safe}.profraw")).unwrap();
        let tail =
            std::ffi::CString::new(format!("{dir}/{:05}.__tail__.profraw", seq + 1)).unwrap();
        // SAFETY: the three symbols are provided by the profiler runtime rustc links
        // into every `-C instrument-coverage` build (the `prod-exec-cov` feature is only
        // ever built that way); both strings are leaked, so the pointers stay valid.
        unsafe {
            __llvm_profile_set_filename(own.into_raw());
            let _ = __llvm_profile_write_file();
            __llvm_profile_reset_counters();
            __llvm_profile_set_filename(tail.into_raw());
        }
    }
}

// ---------------------------------------------------------------------------------
// Strip-equality (P3): remove everything this module adds and get the shipped bytes.
// ---------------------------------------------------------------------------------

/// Parse the probe map of an instrumented module: `(base, probe count)`; `None` when
/// the module carries no [`SECTION_NAME`] section (an uninstrumented module).
pub fn read_probe_map(bytes: &[u8]) -> Result<Option<(u32, usize)>, String> {
    use wasmparser::{Parser, Payload};
    for payload in Parser::new(0).parse_all(bytes) {
        if let Payload::CustomSection(c) = payload.map_err(|e| e.to_string())? {
            if c.name() == SECTION_NAME {
                let json = std::str::from_utf8(c.data()).map_err(|e| e.to_string())?;
                let base = json
                    .strip_prefix("{\"base\":")
                    .and_then(|r| r.split(',').next())
                    .and_then(|n| n.parse::<u32>().ok())
                    .ok_or_else(|| format!("malformed {SECTION_NAME} section: {json}"))?;
                let count = json.matches("\",[").count() + usize::from(json.contains("[[\""));
                // `count` counts the probe entries: each entry is `["file",line,col,"arm"]`.
                let count = if json.contains("\"probes\":[]") {
                    0
                } else {
                    json.matches("[\"").count().max(count)
                };
                return Ok(Some((base, count)));
            }
        }
    }
    Ok(None)
}

/// The probe global range of an instrumented module: globals `[base, base + n)` (defined-global
/// indices; the emitter imports no global).
///
/// The probes are a pure INSERTION into the global index space: the emitter declares its own globals,
/// then the probes, and every LATER pass that appends a global (the CORE-MATH splicer's `__crm_sp`,
/// #534) lands AFTER them, i.e. at its shipped index plus `n`. [`strip`] therefore removes exactly the
/// range and closes the gap at EVERY global-index site, so the result is the shipped bytes for any
/// pass order (the per-site list is in [`strip`]; a site it cannot renumber is an error, never a
/// silent raw copy).
struct ProbeGap {
    base: u32,
    n: u32,
    bad: Option<String>,
}

impl ProbeGap {
    fn contains(&self, g: u32) -> bool {
        g >= self.base && g - self.base < self.n
    }
    fn check(&mut self) -> Result<(), String> {
        match self.bad.take() {
            Some(b) => Err(b),
            None => Ok(()),
        }
    }
}

impl wasm_encoder::reencode::Reencode for ProbeGap {
    type Error = std::convert::Infallible;
    fn global_index(&mut self, g: u32) -> u32 {
        if g < self.base {
            g
        } else if self.contains(g) {
            self.bad = Some(format!(
                "global {g} is a probe global (range [{}, {})) but is referenced outside a probe",
                self.base,
                self.base + self.n
            ));
            g
        } else {
            g - self.n
        }
    }
}

/// Does a constant expression read a global at or above `base` (one [`strip`] would have to renumber)?
fn const_expr_reads_global_at_or_above(
    e: &wasmparser::ConstExpr<'_>,
    base: u32,
) -> Result<bool, String> {
    for op in e.get_operators_reader() {
        if let wasmparser::Operator::GlobalGet { global_index } = op.map_err(|e| e.to_string())? {
            if global_index >= base {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

/// Remove the probe instructions, the probe globals (the range `[base, base + n)`), the `__pe<N>`
/// exports and the probe-map custom section, and renumber every global above the range down by `n`.
///
/// The range is cross-checked against the exports: `__pe<k>` exports global `base + k` for every
/// `k < n`, and `n` is the probe count of the map (a forged / inconsistent map is an error).
///
/// Global-index sites, each handled explicitly: the global section (the range dropped, the init
/// expressions renumbered), the export section (probe exports dropped, global exports renumbered),
/// the code section (probe sequences dropped, every other instruction renumbered; a probe global
/// read or written outside a probe sequence is an error), the CORE-MATH map section (its `sp`,
/// through `crm::splice::remap_map_globals`). A site that is copied RAW must not reference a
/// renumbered global: an imported global, a data / element offset reading a global `>= base`, or a
/// `name` section carrying global names is an error. Every other section is copied raw, and the
/// global / export / code sections are re-encoded with the encoder the emitter uses, so the result
/// is byte-identical to the uninstrumented emission. An uninstrumented module is returned unchanged.
pub fn strip(bytes: &[u8]) -> Result<Vec<u8>, String> {
    use wasm_encoder::reencode::Reencode;
    use wasm_encoder::{
        CodeSection, CustomSection, ExportSection, Function, GlobalSection, Module, RawSection,
    };
    use wasmparser::{
        DataKind, ElementKind, ExternalKind, KnownCustom, Name, Operator, Parser, Payload, TypeRef,
    };

    let Some((base, n_map)) = read_probe_map(bytes)? else {
        return Ok(bytes.to_vec());
    };
    // The range authority: the map's base + count, cross-checked against the `__pe<k>` exports.
    let mut probe_exports: Vec<(usize, u32)> = Vec::new();
    for payload in Parser::new(0).parse_all(bytes) {
        match payload.map_err(|e| e.to_string())? {
            Payload::ExportSection(r) => {
                for ex in r {
                    let ex = ex.map_err(|e| e.to_string())?;
                    if is_probe_export(ex.name) {
                        if ex.kind != ExternalKind::Global {
                            return Err(format!("probe export `{}` is not a global", ex.name));
                        }
                        let k: usize = ex.name[EXPORT_PREFIX.len()..]
                            .parse()
                            .map_err(|_| format!("probe export `{}`: bad ordinal", ex.name))?;
                        probe_exports.push((k, ex.index));
                    }
                }
            }
            Payload::ImportSection(r) => {
                for imp in r {
                    if matches!(imp.map_err(|e| e.to_string())?.ty, TypeRef::Global(_)) {
                        return Err(
                            "an imported global (the probe range is in defined-global indices)"
                                .into(),
                        );
                    }
                }
            }
            _ => {}
        }
    }
    probe_exports.sort_unstable();
    let consistent = probe_exports.len() == n_map
        && probe_exports
            .iter()
            .enumerate()
            .all(|(i, &(k, g))| k == i && g == base + i as u32);
    if !consistent {
        return Err(format!(
            "the probe map (base {base}, {n_map} probes) does not match the `{EXPORT_PREFIX}<k>` exports \
             (each must export global base + k)"
        ));
    }
    let mut gap = ProbeGap {
        base,
        n: n_map as u32,
        bad: None,
    };
    let mut out = Module::new();
    let mut code: Option<CodeSection> = None;
    let flush_code = |out: &mut Module, code: &mut Option<CodeSection>| {
        if let Some(c) = code.take() {
            out.section(&c);
        }
    };
    let raw = |out: &mut Module, id: u8, r: std::ops::Range<usize>| {
        out.section(&RawSection {
            id,
            data: &bytes[r.start..r.end],
        });
    };
    for payload in Parser::new(0).parse_all(bytes) {
        let payload = payload.map_err(|e| e.to_string())?;
        match &payload {
            Payload::Version { .. } | Payload::End(_) => {}
            Payload::CustomSection(c) => {
                flush_code(&mut out, &mut code);
                if c.name() == SECTION_NAME {
                    continue;
                }
                if c.name() == crate::crm::MAP_SECTION {
                    let data = crate::crm::splice::remap_map_globals(c.data(), |g| {
                        let r = gap.global_index(g);
                        gap.check().map(|()| r)
                    })?;
                    out.section(&CustomSection {
                        name: c.name().into(),
                        data: data.into(),
                    });
                    continue;
                }
                if let KnownCustom::Name(names) = c.as_known() {
                    for sub in names {
                        if matches!(sub.map_err(|e| e.to_string())?, Name::Global(_)) {
                            return Err(
                                "a `name` section with global names (not renumbered)".into()
                            );
                        }
                    }
                }
                raw(&mut out, 0, c.range());
            }
            Payload::GlobalSection(reader) => {
                flush_code(&mut out, &mut code);
                let mut g = GlobalSection::new();
                for (i, global) in reader.clone().into_iter().enumerate() {
                    let global = global.map_err(|e| e.to_string())?;
                    if gap.contains(i as u32) {
                        continue;
                    }
                    let ty = gap.global_type(global.ty).map_err(|e| e.to_string())?;
                    let init = gap
                        .const_expr(global.init_expr)
                        .map_err(|e| e.to_string())?;
                    gap.check()?;
                    g.global(ty, &init);
                }
                out.section(&g);
            }
            Payload::ExportSection(reader) => {
                flush_code(&mut out, &mut code);
                let mut e = ExportSection::new();
                for ex in reader.clone() {
                    let ex = ex.map_err(|e| e.to_string())?;
                    if is_probe_export(ex.name) {
                        continue;
                    }
                    let index = if ex.kind == ExternalKind::Global {
                        let r = gap.global_index(ex.index);
                        gap.check()?;
                        r
                    } else {
                        ex.index
                    };
                    e.export(ex.name, gap.export_kind(ex.kind), index);
                }
                out.section(&e);
            }
            Payload::DataSection(reader) => {
                flush_code(&mut out, &mut code);
                for d in reader.clone() {
                    if let DataKind::Active { offset_expr, .. } = d.map_err(|e| e.to_string())?.kind
                    {
                        if const_expr_reads_global_at_or_above(&offset_expr, base)? {
                            return Err(
                                "a data offset reads a global >= the probe base (not renumbered)"
                                    .into(),
                            );
                        }
                    }
                }
                if let Some((id, r)) = payload.as_section() {
                    raw(&mut out, id, r);
                }
            }
            Payload::ElementSection(reader) => {
                flush_code(&mut out, &mut code);
                for el in reader.clone() {
                    let el = el.map_err(|e| e.to_string())?;
                    let offset_reads = match &el.kind {
                        ElementKind::Active { offset_expr, .. } => {
                            const_expr_reads_global_at_or_above(offset_expr, base)?
                        }
                        _ => false,
                    };
                    let item_reads = match &el.items {
                        wasmparser::ElementItems::Expressions(_, exprs) => {
                            let mut any = false;
                            for x in exprs.clone() {
                                any |= const_expr_reads_global_at_or_above(
                                    &x.map_err(|e| e.to_string())?,
                                    base,
                                )?;
                            }
                            any
                        }
                        wasmparser::ElementItems::Functions(_) => false,
                    };
                    if offset_reads || item_reads {
                        return Err(
                            "an element segment reads a global >= the probe base (not renumbered)"
                                .into(),
                        );
                    }
                }
                if let Some((id, r)) = payload.as_section() {
                    raw(&mut out, id, r);
                }
            }
            Payload::CodeSectionStart { .. } => {
                flush_code(&mut out, &mut code);
                code = Some(CodeSection::new());
            }
            Payload::CodeSectionEntry(body) => {
                let mut locals = Vec::new();
                for l in body.get_locals_reader().map_err(|e| e.to_string())? {
                    let (n, ty) = l.map_err(|e| e.to_string())?;
                    locals.push((n, gap.val_type(ty).map_err(|e| e.to_string())?));
                }
                let mut f = Function::new(locals);
                let ops: Vec<Operator> = body
                    .get_operators_reader()
                    .map_err(|e| e.to_string())?
                    .into_iter()
                    .collect::<Result<_, _>>()
                    .map_err(|e| e.to_string())?;
                let mut i = 0;
                while i < ops.len() {
                    if i + 3 < ops.len() {
                        if let (
                            Operator::GlobalGet { global_index: a },
                            Operator::I32Const { value: 1 },
                            Operator::I32Add,
                            Operator::GlobalSet { global_index: b },
                        ) = (&ops[i], &ops[i + 1], &ops[i + 2], &ops[i + 3])
                        {
                            if a == b && gap.contains(*a) {
                                i += 4;
                                continue;
                            }
                        }
                    }
                    let ins = gap.instruction(ops[i].clone()).map_err(|e| e.to_string())?;
                    gap.check()?;
                    f.instruction(&ins);
                    i += 1;
                }
                code.as_mut()
                    .ok_or("code entry outside a code section")?
                    .function(&f);
            }
            other => {
                flush_code(&mut out, &mut code);
                if let Some((id, r)) = other.as_section() {
                    raw(&mut out, id, r);
                }
            }
        }
    }
    flush_code(&mut out, &mut code);
    Ok(out.finish())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn probe_export_names_are_exact() {
        assert!(is_probe_export("__pe0"));
        assert!(is_probe_export("__pe17"));
        assert!(!is_probe_export("__pe"));
        assert!(!is_probe_export("__pex1"));
        assert!(!is_probe_export("__pyths_abi"));
        assert!(!is_probe_export("__ovf"));
    }

    #[test]
    fn wrapper_pushes_a_probe_per_instruction() {
        use wasm_encoder::Instruction;
        begin_module(2);
        let mut f = crate::emit::Function::new(vec![]);
        f.instruction(&Instruction::I32Const(0));
        f.instruction(&Instruction::Drop);
        f.instruction(&Instruction::End);
        let reg = end_module().unwrap();
        assert_eq!(reg.len(), 3, "three pushes, three site probes");
        assert!(reg
            .keys()
            .iter()
            .all(|k| k.file == "crates/pyths_codegen_wasm/src/prod_exec.rs"));
    }

    #[test]
    fn codegen_wasm_emits_probes() {
        let m = pyths_parser::parse(
            "def f(a: int) -> int:
    return a + 1
",
        )
        .unwrap();
        set_enabled(true);
        let o = crate::codegen_wasm(&m);
        let map = read_probe_map(&o.wasm).unwrap();
        assert!(matches!(map, Some((_, n)) if n > 0), "{map:?}");
        // Switched off: the SAME binary emits the shipped bytes — no map, no probes.
        set_enabled(false);
        let off = crate::codegen_wasm(&m);
        set_enabled(true);
        assert_eq!(read_probe_map(&off.wasm).unwrap(), None);
        assert_eq!(strip(&o.wasm).unwrap(), off.wasm);
    }

    #[test]
    fn registry_interns_by_location_and_arm() {
        begin_module(5);
        let loc = Location::caller();
        let a = probe_global(loc, Arm::Site).unwrap();
        let b = probe_global(loc, Arm::Site).unwrap();
        let c = probe_global(loc, Arm::Then).unwrap();
        assert_eq!((a, b, c), (5, 5, 6));
        let reg = end_module().unwrap();
        assert_eq!(reg.len(), 2);
        assert!(reg.section_json().starts_with("{\"base\":5,\"probes\":[["));
        assert!(end_module().is_none());
        assert!(
            probe_global(loc, Arm::Site).is_none(),
            "closed table takes no probe"
        );
    }
}
