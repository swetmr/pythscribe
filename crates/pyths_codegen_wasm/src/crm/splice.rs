//! #534 C3 (requirements §4.2): the splicer `finalize` and the publish gate `verify_final`.
//!
//! `finalize` is the LAST transformation of every emitted module, in BOTH drivers (the Rust CLI after
//! its `wasm-opt`, the pip `build_kernel` after its own). It is the ONE index authority: one remap table
//! built by walking the post-`wasm-opt` import list (placeholders matched by NAME, never position),
//! applied by the re-encoder at every function-index site (`call`, `ref.func`, element segments,
//! exports, start, the `name` section). The used set is the placeholders that SURVIVED `wasm-opt`.
//! Helpers shared by several units (`fma`, `scalbn`, the compiler-rt builtins) are deduplicated by a
//! NORMALISED body key (a raw hash never matches: helper bodies embed callee indices).
//!
//! `verify_final` re-derives every appended body from the EMBEDDED blob through the recorded map and
//! compares it byte-for-byte, checks the notices section, the data at the ONE layout map's addresses,
//! the stack global and the layout invariants (XS-3 (d)), and returns the `FinalModule` -- the only
//! value every byte consumer (the `.wasm` write, the Workers embed, the loaders' imports object) takes.
//!
//! A.4 A4-F (XA4-2): a `pythscribe:crm.num_<entry>` placeholder (i32^arity -> i32, the recipe arity) resolves in
//! the NUM namespace and is remapped DIRECTLY to the spliced `num_<entry>` body (an i32 result needs no NaN
//! canonicalizer); the map records it under `"num"` (written only when non-empty, so a CRM-only module's map text is
//! unchanged). Every address check reads [`super::Layout::reserve_end`] of the spliced consumers, and the notices
//! section is [`Blob::notices_for`] of them: a CRM-only module is byte-identical to the pre-A4-F splice.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use wasm_encoder::reencode::{self, Reencode};
use wasm_encoder::{
    CodeSection, ConstExpr, CustomSection, DataCountSection, DataSection, ExportKind,
    ExportSection, Function, FunctionSection, GlobalSection, GlobalType, ImportSection,
    Instruction, Module, RawSection, TypeSection, ValType,
};
use wasmparser::{DataKind, ExternalKind, FunctionBody, Operator, Parser, Payload, TypeRef};

use super::{Blob, Unit, MAP_SECTION, NOTICES_SECTION, PLACEHOLDER_MODULE};

/// The canonical quiet NaN of every CRM f64 result (R1 / R4).
pub const CANONICAL_NAN_F64: u64 = 0x7ff8_0000_0000_0000;

/// Test-only splicer mutants (each the subject of a paired negative control in `crm_test.rs`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Mutant {
    /// NC-C7: every placeholder remapped one function past its wrapper.
    RemapOffByOne,
    /// `crm-finalize-order` (c): the notices section is never written.
    OmitNotices,
    /// NC-C17: the dedupe key is the RAW body (no normalisation).
    RawBodyHash,
    /// NC-C27 (vii): one appended routine body calls another routine's raw entry.
    CallRawEntry,
    /// NC-C27 (viii): the named helper of `cr_exp`'s unit is classified as a UCD function.
    ConsumerTag(String),
    /// NC-C24 (g): the map section is emitted even when nothing is spliced.
    AlwaysEmitMap,
    /// NC-C11: the canonicalizer removed from the call-site wrapper and the raw entry.
    NoCanon,
    /// NC-C11b (r1 B2): the INPUT canonicalization removed from the call-site wrapper and the raw entry
    /// (a signalling NaN then reaches the core, and `cr_pow(sNaN, +-0)` returns a NaN, not CPython's 1.0).
    NoInputCanon,
}

/// Splice options (all test-only knobs default off: a production build exports no `cr_*` / `__crm_*`).
#[derive(Debug, Clone, Default)]
pub struct Options {
    /// Export the raw entry `__crm_<f>` for these routines (they are spliced even without a placeholder).
    pub export_raw: Vec<String>,
    /// Export the uncanonicalized core `cr_<f>` of every spliced routine.
    pub export_core: bool,
    /// Export the stack global as `__crm_sp` (the W-C5 / W-C11 SPOTs read and force it).
    pub export_sp: bool,
    pub mutant: Option<Mutant>,
}

/// The ONE byte authority: constructible only by a successful `verify_final`.
#[derive(Debug, Clone)]
pub struct FinalModule {
    bytes: Vec<u8>,
    imports: Vec<(String, String)>,
}

impl FinalModule {
    pub fn bytes(&self) -> &[u8] {
        &self.bytes
    }
    pub fn into_bytes(self) -> Vec<u8> {
        self.bytes
    }
    /// The FINAL module's function imports `(module, field)`.
    pub fn imports(&self) -> &[(String, String)] {
        &self.imports
    }
    /// The `math` host imports the final module still carries (the frozen arms only).
    pub fn math_imports(&self) -> BTreeSet<String> {
        self.imports
            .iter()
            .filter(|(m, _)| m == "math")
            .map(|(_, f)| f.clone())
            .collect()
    }
}

// ------------------------------------------------------------------------------------------- parsing
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord)]
struct Sig {
    params: Vec<ValType>,
    results: Vec<ValType>,
}

fn vt(t: wasmparser::ValType) -> Result<ValType, String> {
    Ok(match t {
        wasmparser::ValType::I32 => ValType::I32,
        wasmparser::ValType::I64 => ValType::I64,
        wasmparser::ValType::F32 => ValType::F32,
        wasmparser::ValType::F64 => ValType::F64,
        other => return Err(format!("non-MVP value type {other:?}")),
    })
}

fn sig_of(ft: &wasmparser::FuncType) -> Result<Sig, String> {
    Ok(Sig {
        params: ft
            .params()
            .iter()
            .map(|t| vt(*t))
            .collect::<Result<_, _>>()?,
        results: ft
            .results()
            .iter()
            .map(|t| vt(*t))
            .collect::<Result<_, _>>()?,
    })
}

/// One parsed blob unit.
struct UnitInfo<'a> {
    unit: &'a Unit,
    types: Vec<Sig>,
    func_types: Vec<u32>,
    bodies: Vec<FunctionBody<'a>>,
    exports: HashMap<String, u32>,
    names: HashMap<u32, String>,
    data: Vec<(u32, &'a [u8])>,
    calls: Vec<BTreeSet<u32>>,
    sp_global: Option<u32>,
}

fn parse_unit(unit: &Unit) -> Result<UnitInfo<'_>, String> {
    let mut u = UnitInfo {
        unit,
        types: vec![],
        func_types: vec![],
        bodies: vec![],
        exports: HashMap::new(),
        names: HashMap::new(),
        data: vec![],
        calls: vec![],
        sp_global: None,
    };
    let e = |x: wasmparser::BinaryReaderError| format!("blob unit {}: {x}", unit.name);
    for p in Parser::new(0).parse_all(&unit.bytes) {
        match p.map_err(e)? {
            Payload::TypeSection(r) => {
                for ft in r.into_iter_err_on_gc_types() {
                    u.types.push(sig_of(&ft.map_err(e)?)?);
                }
            }
            Payload::ImportSection(r) => {
                for imp in r {
                    let imp = imp.map_err(e)?;
                    if !matches!(imp.ty, TypeRef::Memory(_)) {
                        return Err(format!(
                            "blob unit {}: routine-module invariant: import {}.{} is not the memory",
                            unit.name, imp.module, imp.name
                        ));
                    }
                }
            }
            Payload::FunctionSection(r) => {
                for t in r {
                    u.func_types.push(t.map_err(e)?);
                }
            }
            Payload::GlobalSection(r) => {
                for (i, g) in r.into_iter().enumerate() {
                    let g = g.map_err(e)?;
                    if i > 0 || !g.ty.mutable || g.ty.content_type != wasmparser::ValType::I32 {
                        return Err(format!(
                            "blob unit {}: routine-module invariant: only one global, the i32 __stack_pointer",
                            unit.name
                        ));
                    }
                    u.sp_global = Some(0);
                }
            }
            Payload::ExportSection(r) => {
                for x in r {
                    let x = x.map_err(e)?;
                    if x.kind == ExternalKind::Func {
                        u.exports.insert(x.name.to_string(), x.index);
                    }
                }
            }
            Payload::TableSection(_) | Payload::ElementSection(_) => {
                return Err(format!(
                    "blob unit {}: routine-module invariant: a table / element section",
                    unit.name
                ));
            }
            Payload::StartSection { .. } => {
                return Err(format!(
                    "blob unit {}: routine-module invariant: a start function",
                    unit.name
                ))
            }
            Payload::CodeSectionEntry(body) => {
                let mut cs = BTreeSet::new();
                let mut r = body.get_operators_reader().map_err(e)?;
                while !r.eof() {
                    match r.read().map_err(e)? {
                        Operator::Call { function_index } => {
                            cs.insert(function_index);
                        }
                        Operator::CallIndirect { .. } => {
                            return Err(format!(
                                "blob unit {}: routine-module invariant: call_indirect",
                                unit.name
                            ))
                        }
                        _ => {}
                    }
                }
                u.calls.push(cs);
                u.bodies.push(body);
            }
            Payload::DataSection(r) => {
                for d in r {
                    let d = d.map_err(e)?;
                    match d.kind {
                        DataKind::Active {
                            memory_index: 0,
                            offset_expr,
                        } => {
                            let off = const_i32(&offset_expr).ok_or_else(|| {
                                format!("blob unit {}: a non-constant data offset", unit.name)
                            })?;
                            u.data.push((off as u32, d.data));
                        }
                        _ => {
                            return Err(format!(
                                "blob unit {}: a passive / non-memory-0 data segment",
                                unit.name
                            ))
                        }
                    }
                }
            }
            Payload::CustomSection(c) if c.name() == "name" => {
                if let wasmparser::KnownCustom::Name(n) = c.as_known() {
                    for sub in n {
                        if let Ok(wasmparser::Name::Function(map)) = sub {
                            for nm in map {
                                let nm = nm.map_err(e)?;
                                u.names.insert(nm.index, nm.name.to_string());
                            }
                        }
                    }
                }
            }
            _ => {}
        }
    }
    Ok(u)
}

fn const_i32(expr: &wasmparser::ConstExpr) -> Option<i32> {
    let mut r = expr.get_operators_reader();
    let a = r.read().ok()?;
    let b = r.read().ok()?;
    match (a, b) {
        (Operator::I32Const { value }, Operator::End) => Some(value),
        _ => None,
    }
}

impl UnitInfo<'_> {
    fn name_of(&self, f: u32) -> String {
        self.names
            .get(&f)
            .cloned()
            .unwrap_or_else(|| format!("{}#{f}", self.unit.name))
    }
    fn reachable(&self, entry: u32) -> BTreeSet<u32> {
        let mut seen = BTreeSet::new();
        let mut todo = vec![entry];
        while let Some(f) = todo.pop() {
            if seen.insert(f) {
                if let Some(cs) = self.calls.get(f as usize) {
                    todo.extend(cs.iter().copied());
                }
            }
        }
        seen
    }
    fn sig(&self, f: u32) -> &Sig {
        &self.types[self.func_types[f as usize] as usize]
    }
}

/// The probe stripper of the region-evidence test build (`prod_exec::strip`, feature `prod-exec`): the ONE
/// global index this section records (`sp`, the `__crm_sp` global) rewritten through `f`. The payload must
/// be exactly what [`CrmMap::to_json`] writes (a non-canonical payload is an error, never a silent rewrite),
/// so every other byte of the section is unchanged. Never compiled into a shipped binary.
#[cfg(feature = "prod-exec")]
pub fn remap_map_globals(
    data: &[u8],
    f: impl FnOnce(u32) -> Result<u32, String>,
) -> Result<Vec<u8>, String> {
    let text = std::str::from_utf8(data).map_err(|e| format!("{MAP_SECTION}: {e}"))?;
    let mut map = CrmMap::from_json(text)?;
    if map.to_json() != text {
        return Err(format!(
            "{MAP_SECTION}: the payload is not in its canonical form (cannot rewrite it byte-exactly)"
        ));
    }
    map.sp = f(map.sp)?;
    Ok(map.to_json().into_bytes())
}

// ------------------------------------------------------------------------------------------- remaps
/// The blob-body re-encoder: unit-local function index -> final index; `__stack_pointer` -> `__crm_sp`.
struct BlobRemap<'m> {
    funcs: &'m HashMap<u32, u32>,
    sp: u32,
    bad: Option<String>,
}

impl Reencode for BlobRemap<'_> {
    type Error = std::convert::Infallible;
    fn function_index(&mut self, f: u32) -> u32 {
        match self.funcs.get(&f) {
            Some(x) => *x,
            None => {
                self.bad = Some(format!(
                    "an appended body calls unit function {f}, which was not appended"
                ));
                u32::MAX
            }
        }
    }
    fn global_index(&mut self, g: u32) -> u32 {
        if g != 0 {
            self.bad = Some(format!(
                "an appended body uses global {g} (the routine module has only __stack_pointer)"
            ));
        }
        self.sp
    }
    fn type_index(&mut self, t: u32) -> u32 {
        self.bad = Some(format!(
            "an appended body uses type index {t} (call_indirect / a typed block: outside the WASM MVP subset the splicer admits)"
        ));
        t
    }
}

fn reencode_body(body: &FunctionBody<'_>, r: &mut BlobRemap<'_>) -> Result<Vec<u8>, String> {
    let mut f = r
        .new_function_with_parsed_locals(body)
        .map_err(|e| format!("{e:?}"))?;
    let mut ops = body.get_operators_reader().map_err(|e| e.to_string())?;
    while !ops.eof() {
        let ins = r
            .parse_instruction(&mut ops)
            .map_err(|e| format!("{e:?}"))?;
        f.instruction(&ins);
    }
    if let Some(b) = r.bad.take() {
        return Err(b);
    }
    Ok(f.into_raw_body())
}

/// The user-module re-encoder: the ONE remap table (old function index -> new).
struct UserRemap {
    funcs: Vec<u32>,
}

impl Reencode for UserRemap {
    type Error = std::convert::Infallible;
    fn function_index(&mut self, f: u32) -> u32 {
        self.funcs[f as usize]
    }
}

fn re<T>(r: Result<T, reencode::Error<std::convert::Infallible>>) -> Result<T, String> {
    r.map_err(|e| format!("re-encode: {e:?}"))
}

// ------------------------------------------------------------------------------------------- the plan
/// The appended-function plan, shared by `finalize` (which emits it) and `verify_final` (which
/// re-derives it from the recorded map).
#[derive(Debug, Clone, PartialEq, Eq)]
struct MapFunc {
    /// final function index
    i: u32,
    unit: String,
    local: u32,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
struct CrmMap {
    first: u32,
    sp: u32,
    funcs: Vec<MapFunc>,
    aliases: Vec<MapFunc>,
    canon: u32,
    wrappers: BTreeMap<String, u32>,
    raw: BTreeMap<String, u32>,
    core: BTreeMap<String, u32>,
    units: Vec<String>,
    routines: Vec<String>,
    /// A4-F: NUM entry -> the final index of its spliced body (the direct target of its placeholder)
    num: BTreeMap<String, u32>,
}

impl CrmMap {
    fn to_json(&self) -> String {
        let fl = |v: &Vec<MapFunc>| {
            v.iter()
                .map(|f| format!("[{},\"{}\",{}]", f.i, f.unit, f.local))
                .collect::<Vec<_>>()
                .join(",")
        };
        let mp = |m: &BTreeMap<String, u32>| {
            m.iter()
                .map(|(k, v)| format!("\"{k}\":{v}"))
                .collect::<Vec<_>>()
                .join(",")
        };
        let ls = |v: &Vec<String>| {
            v.iter()
                .map(|s| format!("\"{s}\""))
                .collect::<Vec<_>>()
                .join(",")
        };
        // A4-F: the `num` member only when non-empty, so a CRM-only module's map text is unchanged
        let num = if self.num.is_empty() {
            String::new()
        } else {
            format!(",\"num\":{{{}}}", mp(&self.num))
        };
        format!(
            "{{\"v\":1,\"first\":{},\"sp\":{},\"funcs\":[{}],\"aliases\":[{}],\"canon\":{},\"wrappers\":{{{}}},\"raw\":{{{}}},\"core\":{{{}}},\"units\":[{}],\"routines\":[{}]{}}}",
            self.first, self.sp, fl(&self.funcs), fl(&self.aliases), self.canon, mp(&self.wrappers), mp(&self.raw),
            mp(&self.core), ls(&self.units), ls(&self.routines), num
        )
    }
    fn from_json(s: &str) -> Result<CrmMap, String> {
        let v: serde_json::Value =
            serde_json::from_str(s).map_err(|e| format!("{MAP_SECTION}: {e}"))?;
        let n = |x: &serde_json::Value| {
            x.as_u64()
                .map(|n| n as u32)
                .ok_or_else(|| format!("{MAP_SECTION}: malformed"))
        };
        let fl = |x: &serde_json::Value| -> Result<Vec<MapFunc>, String> {
            x.as_array()
                .ok_or("malformed")?
                .iter()
                .map(|t| {
                    Ok(MapFunc {
                        i: n(&t[0])?,
                        unit: t[1].as_str().ok_or("unit")?.to_string(),
                        local: n(&t[2])?,
                    })
                })
                .collect()
        };
        let mp = |x: &serde_json::Value| -> Result<BTreeMap<String, u32>, String> {
            x.as_object()
                .ok_or("malformed")?
                .iter()
                .map(|(k, v)| Ok((k.clone(), n(v)?)))
                .collect()
        };
        let ls = |x: &serde_json::Value| -> Vec<String> {
            x.as_array()
                .map(|a| {
                    a.iter()
                        .filter_map(|s| s.as_str().map(String::from))
                        .collect()
                })
                .unwrap_or_default()
        };
        Ok(CrmMap {
            first: n(&v["first"])?,
            sp: n(&v["sp"])?,
            funcs: fl(&v["funcs"])?,
            aliases: fl(&v["aliases"])?,
            canon: n(&v["canon"])?,
            wrappers: mp(&v["wrappers"])?,
            raw: mp(&v["raw"])?,
            core: mp(&v["core"])?,
            units: ls(&v["units"]),
            routines: ls(&v["routines"]),
            num: if v.get("num").is_some() {
                mp(&v["num"])?
            } else {
                BTreeMap::new()
            },
        })
    }
    fn local_to_final(&self, unit: &str) -> HashMap<u32, u32> {
        self.funcs
            .iter()
            .chain(self.aliases.iter())
            .filter(|f| f.unit == unit)
            .map(|f| (f.local, f.i))
            .collect()
    }
}

// The generated bodies (wrapper, canonicalizer, raw entry): ONE constructor, used by `finalize` to emit
// and by `verify_final` to re-derive.
fn canon_body(no_canon: bool) -> Vec<u8> {
    let mut f = Function::new(vec![]);
    if no_canon {
        f.instruction(&Instruction::LocalGet(0));
    } else {
        // select(x, NaN, x == x): x itself unless x is a NaN, then the ONE canonical quiet NaN
        f.instruction(&Instruction::LocalGet(0));
        f.instruction(&Instruction::F64Const(f64::from_bits(CANONICAL_NAN_F64)));
        f.instruction(&Instruction::LocalGet(0));
        f.instruction(&Instruction::LocalGet(0));
        f.instruction(&Instruction::F64Eq);
        f.instruction(&Instruction::Select);
    }
    f.instruction(&Instruction::End);
    f.into_raw_body()
}

/// The call-site wrapper (and, with `reset`, the raw entry): canonicalize every f64 ARGUMENT, call the
/// core, canonicalize the RESULT. Input canonicalization (r1 B2) is the ONE place where a NaN input's
/// quietness and payload stop mattering: the core then decides every NaN input by CLASS, as CPython's
/// `math_pow` / `float_pow` do (`pow(sNaN, +-0) == pow(1.0, sNaN) == 1.0`). Without it the answer for a
/// signalling NaN depends on the host (V8 quiets it at the JS->WASM boundary, wasmtime does not).
fn wrapper_body(arity: u32, core: u32, canon: u32, canon_inputs: bool) -> Vec<u8> {
    wrapper_tail(Function::new(vec![]), arity, core, canon, canon_inputs)
}

/// The raw entry: reset the CRM stack pointer `sp` to `top`, then the call-site wrapper.
fn raw_entry_body(
    arity: u32,
    core: u32,
    canon: u32,
    sp: u32,
    top: u32,
    canon_inputs: bool,
) -> Vec<u8> {
    let mut f = Function::new(vec![]);
    f.instruction(&Instruction::I32Const(top as i32));
    f.instruction(&Instruction::GlobalSet(sp));
    wrapper_tail(f, arity, core, canon, canon_inputs)
}

/// The index of the CRM stack global `__crm_sp`, which the splicer appends after every
/// global of the user module `up`.
fn crm_sp_global(up: &UserParse<'_>) -> u32 {
    up.n_global_imports + up.n_globals
}

fn wrapper_tail(mut f: Function, arity: u32, core: u32, canon: u32, canon_inputs: bool) -> Vec<u8> {
    for k in 0..arity {
        if canon_inputs {
            // select(x, NaN, x == x), inline: the same canonicalizer as the result's
            f.instruction(&Instruction::LocalGet(k));
            f.instruction(&Instruction::F64Const(f64::from_bits(CANONICAL_NAN_F64)));
            f.instruction(&Instruction::LocalGet(k));
            f.instruction(&Instruction::LocalGet(k));
            f.instruction(&Instruction::F64Eq);
            f.instruction(&Instruction::Select);
        } else {
            f.instruction(&Instruction::LocalGet(k));
        }
    }
    f.instruction(&Instruction::Call(core));
    f.instruction(&Instruction::Call(canon));
    f.instruction(&Instruction::End);
    f.into_raw_body()
}

fn f64_sig(arity: u32) -> Sig {
    Sig {
        params: vec![ValType::F64; arity as usize],
        results: vec![ValType::F64],
    }
}

fn i32_sig(arity: u32) -> Sig {
    Sig {
        params: vec![ValType::I32; arity as usize],
        results: vec![ValType::I32],
    }
}

/// The consumers of the spliced units named in a map's `units` list (map order is unit order; duplicates folded).
fn consumers_of<'b>(blob: &'b Blob, units: &[String]) -> Vec<&'b str> {
    let mut out: Vec<&str> = vec![];
    for un in units {
        if let Some(u) = blob.units.iter().find(|u| &u.name == un) {
            if !out.contains(&u.consumer.as_str()) {
                out.push(u.consumer.as_str());
            }
        }
    }
    out
}

/// The dedupe key (requirements §4.2 S4): the body with every `call` immediate replaced by the CALLEE's
/// key (bottom-up; a cycle is a hard error), every `__stack_pointer` use by its symbol, plus the
/// signature and locals. A body with an i32.const inside the spliced data range is keyed by its unit
/// (never merged across units); keys never cross consumers.
fn dedupe_keys(
    u: &UnitInfo<'_>,
    splice_lo: u32,
    splice_hi: u32,
    raw: bool,
) -> Result<HashMap<u32, String>, String> {
    fn key(
        u: &UnitInfo<'_>,
        f: u32,
        memo: &mut HashMap<u32, String>,
        stack: &mut Vec<u32>,
        lo: u32,
        hi: u32,
        raw: bool,
    ) -> Result<String, String> {
        if let Some(k) = memo.get(&f) {
            return Ok(k.clone());
        }
        if stack.contains(&f) {
            return Err(format!(
                "blob unit {}: a call cycle through {}",
                u.unit.name,
                u.name_of(f)
            ));
        }
        stack.push(f);
        let body = &u.bodies[f as usize];
        let mut s = format!("{}|{:?}|", u.unit.consumer, u.sig(f));
        let mut data_ref = false;
        if raw {
            s.push_str(&format!("{:?}", &u.unit.bytes[body.range()]));
        } else {
            let mut ops = body.get_operators_reader().map_err(|e| e.to_string())?;
            if let Ok(locals) = body.get_locals_reader() {
                for l in locals.into_iter().flatten() {
                    s.push_str(&format!("L{}{:?};", l.0, l.1));
                }
            }
            while !ops.eof() {
                let op = ops.read().map_err(|e| e.to_string())?;
                match op {
                    Operator::Call { function_index } => {
                        let k = key(u, function_index, memo, stack, lo, hi, raw)?;
                        s.push_str(&format!("call({k});"));
                    }
                    Operator::GlobalGet { .. } => s.push_str("gget(sp);"),
                    Operator::GlobalSet { .. } => s.push_str("gset(sp);"),
                    Operator::I32Const { value } => {
                        if (value as u32) >= lo && (value as u32) < hi {
                            data_ref = true;
                        }
                        s.push_str(&format!("{op:?};"));
                    }
                    other => s.push_str(&format!("{other:?};")),
                }
            }
        }
        if data_ref || raw {
            s = format!("unit={}|{s}", u.unit.name);
        }
        stack.pop();
        memo.insert(f, s.clone());
        Ok(s)
    }
    let mut memo = HashMap::new();
    for f in 0..u.bodies.len() as u32 {
        key(u, f, &mut memo, &mut vec![], splice_lo, splice_hi, raw)?;
    }
    Ok(memo)
}

/// The spliced routines' plan for a set of used routine names.
struct Plan<'b> {
    units: Vec<UnitInfo<'b>>,
    /// (unit index, local fn) in emission order, with its final index; aliases point at an earlier one
    funcs: Vec<(usize, u32, u32)>,
    aliases: Vec<(usize, u32, u32)>,
    routines: Vec<String>,
}

fn plan<'b>(
    blob: &'b Blob,
    routines: &[String],
    num: &[String],
    first: u32,
    mutant: Option<&Mutant>,
) -> Result<Plan<'b>, String> {
    let mut by_unit: Vec<(usize, Vec<u32>)> = vec![];
    let mut units: Vec<UnitInfo<'b>> = vec![];
    for (ui, unit) in blob.units.iter().enumerate() {
        // the routines are CRM names (`Blob::entry`), the A4-F entries NUM names (`entry_in("NUM", ..)`); a UCD
        // unit is spliced by MU3, not here
        let names: &[String] = match unit.consumer.as_str() {
            "CRM" => routines,
            "NUM" => num,
            _ => continue,
        };
        let used: Vec<&String> = names
            .iter()
            .filter(|r| unit.entries.iter().any(|e| &e.name == *r))
            .collect();
        if used.is_empty() {
            continue;
        }
        let info = parse_unit(unit)?;
        let mut reach = BTreeSet::new();
        for r in used {
            let e = unit.entries.iter().find(|e| &e.name == r).expect("entry");
            let idx = *info
                .exports
                .get(&e.symbol)
                .ok_or_else(|| format!("blob unit {}: no export {}", unit.name, e.symbol))?;
            reach.extend(info.reachable(idx));
        }
        by_unit.push((ui, reach.into_iter().collect()));
        units.push(info);
    }
    // the data-reference key range: the reservation of the spliced consumers (a CRM-only module: SRE_END, the
    // pre-A4-F SPLICE_END, so its dedupe keys -- and bytes -- are unchanged)
    let consumers: Vec<&str> = units.iter().map(|u| u.unit.consumer.as_str()).collect();
    let (lo, hi) = (blob.layout.stack_top, blob.layout.reserve_end(consumers));
    let raw = matches!(mutant, Some(Mutant::RawBodyHash));
    let mut key_to_final: HashMap<String, u32> = HashMap::new();
    let mut funcs = vec![];
    let mut aliases = vec![];
    let mut next = first;
    for (k, (_ui, locals)) in by_unit.iter().enumerate() {
        let keys = dedupe_keys(&units[k], lo, hi, raw)?;
        for &f in locals {
            let key = keys[&f].clone();
            if let Some(&fin) = key_to_final.get(&key) {
                aliases.push((k, f, fin));
            } else {
                key_to_final.insert(key, next);
                funcs.push((k, f, next));
                next += 1;
            }
        }
    }
    Ok(Plan {
        units,
        funcs,
        aliases,
        routines: routines.to_vec(),
    })
}

// ------------------------------------------------------------------------------------------- finalize
/// Splice with the EMBEDDED blob and no test knob.
pub fn finalize(user: &[u8]) -> Result<Vec<u8>, String> {
    finalize_with(user, Blob::embedded(), &Options::default())
}

/// #534 C6 (requirements §4.10 mechanism 1): the STANDALONE routine module of ONE CRM routine, the JS
/// runtime's `crm/<f>.js` payload. It is the SAME splicer over an empty module (one memory covering the CRM
/// reservation, not exported) with the raw entry of `routine` exported, then the ONE publish gate. The result
/// has zero imports, exactly one export `__crm_<routine>`, the notices section, and bodies re-derived from the
/// blob by `verify_final` (C3's standalone-mode exit; `crm-js-fresh`, NC-C23).
pub fn standalone_module(routine: &str) -> Result<FinalModule, String> {
    standalone_module_with(routine, Blob::embedded())
}

/// Every export name and every import `module.field` (of ANY kind) of a module, in section order.
pub fn export_and_import_names(bytes: &[u8]) -> Result<(Vec<String>, Vec<String>), String> {
    let (mut ex, mut im) = (vec![], vec![]);
    for p in Parser::new(0).parse_all(bytes) {
        match p.map_err(|e| e.to_string())? {
            Payload::ExportSection(r) => {
                for e in r {
                    ex.push(e.map_err(|e| e.to_string())?.name.to_string());
                }
            }
            Payload::ImportSection(r) => {
                for i in r {
                    let i = i.map_err(|e| e.to_string())?;
                    im.push(format!("{}.{}", i.module, i.name));
                }
            }
            _ => {}
        }
    }
    Ok((ex, im))
}

pub fn standalone_module_with(routine: &str, blob: &Blob) -> Result<FinalModule, String> {
    if !super::CRM_ROUTINES.contains(&routine) {
        return Err(format!("`{routine}` is not a CRM routine"));
    }
    let reserve = u64::from(blob.layout.reserve_end(["CRM"]));
    let mut mem = wasm_encoder::MemorySection::new();
    mem.memory(wasm_encoder::MemoryType {
        minimum: reserve.div_ceil(65536).max(1),
        maximum: None,
        memory64: false,
        shared: false,
        page_size_log2: None,
    });
    // the splicer appends into the user's code section, emitted after its last entry, so the "empty"
    // module carries ONE trivial unexported function (`() -> ()`, an empty body: 4 bytes)
    let mut types = TypeSection::new();
    types.ty().function([], []);
    let mut funcs = FunctionSection::new();
    funcs.function(0);
    let mut code = CodeSection::new();
    let mut body = Function::new([]);
    body.instruction(&Instruction::End);
    code.function(&body);
    let mut m = Module::new();
    m.section(&types);
    m.section(&funcs);
    m.section(&mem);
    // the splicer adds the raw entry to the user's export section (here: empty, so the module's
    // exports are exactly `__crm_<routine>`)
    m.section(&ExportSection::new());
    m.section(&code);
    let user = m.finish();
    let bytes = finalize_with(
        &user,
        blob,
        &Options {
            export_raw: vec![routine.to_string()],
            ..Default::default()
        },
    )?;
    verify_final_with(&bytes, blob).map_err(|p| p.join("; "))
}

struct UserParse<'a> {
    func_imports: Vec<(String, String, u32)>,
    n_global_imports: u32,
    n_globals: u32,
    n_defined_funcs: u32,
    n_types: u32,
    types: Vec<Sig>,
    memory_min_pages: Option<u64>,
    has_start: bool,
    payloads: Vec<Payload<'a>>,
}

fn parse_user(user: &[u8]) -> Result<UserParse<'_>, String> {
    let mut u = UserParse {
        func_imports: vec![],
        n_global_imports: 0,
        n_globals: 0,
        n_defined_funcs: 0,
        n_types: 0,
        types: vec![],
        memory_min_pages: None,
        has_start: false,
        payloads: vec![],
    };
    for p in Parser::new(0).parse_all(user) {
        let p = p.map_err(|e| format!("the module does not parse: {e}"))?;
        match &p {
            Payload::TypeSection(r) => {
                for ft in r.clone().into_iter_err_on_gc_types() {
                    u.types.push(sig_of(&ft.map_err(|e| e.to_string())?)?);
                }
                u.n_types = u.types.len() as u32;
            }
            Payload::ImportSection(r) => {
                for imp in r.clone() {
                    let imp = imp.map_err(|e| e.to_string())?;
                    match imp.ty {
                        TypeRef::Func(t) => {
                            u.func_imports
                                .push((imp.module.to_string(), imp.name.to_string(), t))
                        }
                        TypeRef::Global(_) => u.n_global_imports += 1,
                        TypeRef::Memory(_) => {
                            return Err("an emitted module must DEFINE its memory".into())
                        }
                        _ => {}
                    }
                }
            }
            Payload::FunctionSection(r) => u.n_defined_funcs = r.count(),
            Payload::GlobalSection(r) => u.n_globals = r.count(),
            Payload::MemorySection(r) => {
                for m in r.clone() {
                    u.memory_min_pages = Some(m.map_err(|e| e.to_string())?.initial);
                }
            }
            Payload::StartSection { .. } => u.has_start = true,
            _ => {}
        }
        u.payloads.push(p);
    }
    Ok(u)
}

pub fn finalize_with(user: &[u8], blob: &Blob, opts: &Options) -> Result<Vec<u8>, String> {
    let up = parse_user(user)?;
    let mutant = opts.mutant.as_ref();
    // the used set: the placeholders that SURVIVED wasm-opt, matched by NAME
    let mut placeholder_of: HashMap<u32, String> = HashMap::new();
    let mut routines: Vec<String> = vec![];
    // A4-F: the NUM placeholders `num_<entry>` (import index -> entry) and the used entries, in first-use order
    let mut num_placeholder_of: HashMap<u32, String> = HashMap::new();
    let mut num: Vec<String> = vec![];
    for (i, (m, f, t)) in up.func_imports.iter().enumerate() {
        if m != PLACEHOLDER_MODULE {
            continue;
        }
        if let Some(e) = f.strip_prefix("num_") {
            let (_, ent) = blob
                .entry_in("NUM", e)
                .ok_or_else(|| format!("placeholder `{m}.{f}`: no such NUM entry in the blob"))?;
            if up.types.get(*t as usize) != Some(&i32_sig(ent.arity)) {
                return Err(format!(
                    "placeholder `{m}.{f}` has the wrong signature (expected i32^{} -> i32)",
                    ent.arity
                ));
            }
            num_placeholder_of.insert(i as u32, e.to_string());
            if !num.contains(&e.to_string()) {
                num.push(e.to_string());
            }
            continue;
        }
        let r = f
            .strip_prefix("cr_")
            .ok_or_else(|| format!("placeholder `{m}.{f}` is not a cr_<routine> name"))?;
        let (_, e) = blob
            .entry(r)
            .ok_or_else(|| format!("placeholder `{m}.{f}`: no such routine in the blob"))?;
        if e.f32 || up.types.get(*t as usize) != Some(&f64_sig(e.arity)) {
            return Err(format!(
                "placeholder `{m}.{f}` has the wrong signature (expected f64^{} -> f64)",
                e.arity
            ));
        }
        placeholder_of.insert(i as u32, r.to_string());
        if !routines.contains(&r.to_string()) {
            routines.push(r.to_string());
        }
    }
    for r in &opts.export_raw {
        blob.entry(r)
            .ok_or_else(|| format!("--crm-export-raw: no routine `{r}`"))?;
        if !routines.contains(r) {
            routines.push(r.clone());
        }
    }
    if routines.is_empty() && num.is_empty() {
        if matches!(mutant, Some(Mutant::AlwaysEmitMap)) {
            let mut out = user.to_vec();
            let cs = CustomSection {
                name: MAP_SECTION.into(),
                data: CrmMap::default().to_json().into_bytes().into(),
            };
            let mut m = Module::new();
            m.section(&cs);
            out.extend_from_slice(&m.finish()[8..]);
            return Ok(out);
        }
        return Ok(user.to_vec()); // nothing to splice: finalize is the IDENTITY (+0 contract, NC-C24 (g))
    }
    // canonical routine order (CRM_ROUTINES order, then any other)
    routines.sort_by_key(|r| {
        super::CRM_ROUTINES
            .iter()
            .position(|x| x == r)
            .unwrap_or(usize::MAX)
    });
    if up.has_start {
        return Err("routine-module invariant: the module has a start function".into());
    }
    let pages = up.memory_min_pages.ok_or("the module defines no memory")?;
    let mut spliced: Vec<&str> = vec![];
    if !routines.is_empty() {
        spliced.push("CRM");
    }
    if !num.is_empty() {
        spliced.push("NUM");
    }
    let reserve = blob.layout.reserve_end(spliced.iter().copied());
    if pages * 65536 < reserve as u64 {
        return Err(format!(
            "the module's memory ({pages} page(s)) does not cover the spliced region [0, {reserve})"
        ));
    }

    // --- the ONE remap table
    let n_imp_old = up.func_imports.len() as u32;
    let n_ph = (placeholder_of.len() + num_placeholder_of.len()) as u32;
    let n_imp_new = n_imp_old - n_ph;
    let first = n_imp_new + up.n_defined_funcs;
    let pl = plan(blob, &routines, &num, first, mutant)?;
    let mut next = first + pl.funcs.len() as u32;
    let canon = next;
    next += 1;
    let mut wrappers = BTreeMap::new();
    for r in &routines {
        if placeholder_of.values().any(|x| x == r) {
            wrappers.insert(r.clone(), next);
            next += 1;
        }
    }
    let mut raw_entries = BTreeMap::new();
    for r in &routines {
        if opts.export_raw.contains(r) {
            raw_entries.insert(r.clone(), next);
            next += 1;
        }
    }
    let sp = crm_sp_global(&up);
    // the entry (`cr_<f>`) final index of each routine
    let mut core_idx: BTreeMap<String, u32> = BTreeMap::new();
    for r in &routines {
        let (unit, e) = blob.entry(r).expect("entry");
        let k = pl
            .units
            .iter()
            .position(|u| u.unit.name == unit.name)
            .expect("unit");
        let local = pl.units[k].exports[&e.symbol];
        let fin = pl
            .funcs
            .iter()
            .chain(pl.aliases.iter())
            .find(|(kk, f, _)| *kk == k && *f == local)
            .map(|x| x.2)
            .expect("planned");
        core_idx.insert(r.clone(), fin);
    }
    // A4-F: the final index of each used NUM entry's body (the placeholder's direct target)
    let mut num_idx: BTreeMap<String, u32> = BTreeMap::new();
    for e in &num {
        let (unit, ent) = blob.entry_in("NUM", e).expect("checked above");
        let k = pl
            .units
            .iter()
            .position(|u| u.unit.name == unit.name)
            .expect("unit");
        let local = *pl.units[k]
            .exports
            .get(&ent.symbol)
            .ok_or_else(|| format!("blob unit {}: no export {}", unit.name, ent.symbol))?;
        let fin = pl
            .funcs
            .iter()
            .chain(pl.aliases.iter())
            .find(|(kk, f, _)| *kk == k && *f == local)
            .map(|x| x.2)
            .expect("planned");
        num_idx.insert(e.clone(), fin);
    }
    let mut remap: Vec<u32> = Vec::with_capacity((n_imp_old + up.n_defined_funcs) as usize);
    let mut kept = 0u32;
    for i in 0..n_imp_old {
        if let Some(e) = num_placeholder_of.get(&i) {
            remap.push(num_idx[e]);
        } else if let Some(r) = placeholder_of.get(&i) {
            let w = wrappers[r];
            remap.push(if matches!(mutant, Some(Mutant::RemapOffByOne)) {
                w + 1
            } else {
                w
            });
        } else {
            remap.push(kept);
            kept += 1;
        }
    }
    for d in 0..up.n_defined_funcs {
        remap.push(n_imp_new + d);
    }

    // --- the A2 call-edge assertion (cross-consumer edges; no call into a raw entry)
    let consumer_of = |k: usize, f: u32| -> String {
        if let Some(Mutant::ConsumerTag(h)) = mutant {
            if pl.units[k].name_of(f) == *h {
                return "UCD".into();
            }
        }
        pl.units[k].unit.consumer.clone()
    };
    for &(k, f, _) in &pl.funcs {
        for &g in &pl.units[k].calls[f as usize] {
            let (cf, cg) = (consumer_of(k, f), consumer_of(k, g));
            if cf != cg && !(cf == "SRE" && cg == "UCD") {
                return Err(format!(
                    "cross-consumer call {} -> {} ({cf} -> {cg}): only the regex engine may call the Unicode tables",
                    pl.units[k].name_of(f),
                    pl.units[k].name_of(g)
                ));
            }
        }
    }
    if matches!(mutant, Some(Mutant::CallRawEntry)) && raw_entries.len() >= 2 {
        let mut it = raw_entries.keys();
        let (a, b) = (it.next().unwrap(), it.next().unwrap());
        return Err(format!("cr_{a} -> __crm_{b} (raw entry): a spliced function calls a raw entry, which is not allowed"));
    }

    // --- emit
    let mut module = Module::new();
    let mut ur = UserRemap { funcs: remap };
    let mut new_types: BTreeMap<Sig, u32> = BTreeMap::new();
    let mut new_type_list: Vec<Sig> = vec![];
    let mut type_for = |s: Sig, base: u32| -> u32 {
        if let Some(t) = new_types.get(&s) {
            return *t;
        }
        let t = base + new_type_list.len() as u32;
        new_types.insert(s.clone(), t);
        new_type_list.push(s);
        t
    };
    let tbase = up.n_types;
    let mut appended_types: Vec<u32> = vec![];
    for &(k, f, _) in &pl.funcs {
        appended_types.push(type_for(pl.units[k].sig(f).clone(), tbase));
    }
    let canon_t = type_for(f64_sig(1), tbase);
    let by_index = |m: &BTreeMap<String, u32>| -> Vec<(String, u32)> {
        let mut v: Vec<(String, u32)> = m.iter().map(|(k, i)| (k.clone(), *i)).collect();
        v.sort_by_key(|x| x.1);
        v
    };
    let wrap_list = by_index(&wrappers);
    let raw_list = by_index(&raw_entries);
    let wrap_t: Vec<u32> = wrap_list
        .iter()
        .map(|(r, _)| type_for(f64_sig(blob.entry(r).unwrap().1.arity), tbase))
        .collect();
    let raw_t: Vec<u32> = raw_list
        .iter()
        .map(|(r, _)| type_for(f64_sig(blob.entry(r).unwrap().1.arity), tbase))
        .collect();

    let mut map = CrmMap {
        first,
        sp,
        funcs: pl
            .funcs
            .iter()
            .map(|&(k, f, i)| MapFunc {
                i,
                unit: pl.units[k].unit.name.clone(),
                local: f,
            })
            .collect(),
        aliases: pl
            .aliases
            .iter()
            .map(|&(k, f, i)| MapFunc {
                i,
                unit: pl.units[k].unit.name.clone(),
                local: f,
            })
            .collect(),
        canon,
        wrappers: wrappers.clone(),
        raw: raw_entries.clone(),
        core: BTreeMap::new(),
        units: pl.units.iter().map(|u| u.unit.name.clone()).collect(),
        routines: pl.routines.clone(),
        num: num_idx.clone(),
    };
    if opts.export_core {
        map.core = core_idx.clone();
    }
    let no_canon = matches!(mutant, Some(Mutant::NoCanon));
    let canon_inputs = !matches!(mutant, Some(Mutant::NoInputCanon));
    let has_global_section = up
        .payloads
        .iter()
        .any(|p| matches!(p, Payload::GlobalSection(_)));
    let mut global_done = false;
    let mut saw_type = false;
    let mut saw_code = false;
    let mut saw_data = false;
    let mut user_data_count = 0u32;
    for p in &up.payloads {
        if let Payload::DataSection(r) = p {
            user_data_count = r.count();
        }
    }
    let blob_segments: Vec<(u32, &[u8])> = pl
        .units
        .iter()
        .flat_map(|u| u.data.iter().copied())
        .collect();
    let mut pending_code_entries: Vec<FunctionBody<'_>> = vec![];
    let mut code_count = 0u32;
    for p in &up.payloads {
        // a module whose optimizer removed every user global still gets `__crm_sp`, in the global
        // section's slot (after memory, before export / start / element / data count / code / data)
        if !has_global_section && !global_done {
            if let Some((id, _)) = p.as_section() {
                if (7..=12).contains(&id) && id != 0 {
                    let mut gs = GlobalSection::new();
                    gs.global(
                        GlobalType {
                            val_type: ValType::I32,
                            mutable: true,
                            shared: false,
                        },
                        &ConstExpr::i32_const(blob.layout.stack_top as i32),
                    );
                    module.section(&gs);
                    global_done = true;
                }
            }
        }
        match p {
            Payload::Version { .. } => {}
            Payload::TypeSection(r) => {
                saw_type = true;
                let mut ts = TypeSection::new();
                re(ur.parse_type_section(&mut ts, r.clone()))?;
                for s in &new_type_list {
                    ts.ty().function(s.params.clone(), s.results.clone());
                }
                module.section(&ts);
            }
            Payload::ImportSection(r) => {
                if !saw_type {
                    return Err("an import section before any type section".into());
                }
                let mut is = ImportSection::new();
                for imp in r.clone() {
                    let imp = imp.map_err(|e| e.to_string())?;
                    if imp.module == PLACEHOLDER_MODULE {
                        continue;
                    }
                    re(ur.parse_import(&mut is, imp))?;
                }
                if !is.is_empty() {
                    module.section(&is);
                }
                let _ = &is;
            }
            Payload::FunctionSection(r) => {
                let mut fs = FunctionSection::new();
                re(ur.parse_function_section(&mut fs, r.clone()))?;
                for &t in appended_types
                    .iter()
                    .chain(std::iter::once(&canon_t))
                    .chain(wrap_t.iter())
                    .chain(raw_t.iter())
                {
                    fs.function(t);
                }
                module.section(&fs);
            }
            Payload::GlobalSection(r) => {
                let mut gs = GlobalSection::new();
                re(ur.parse_global_section(&mut gs, r.clone()))?;
                gs.global(
                    GlobalType {
                        val_type: ValType::I32,
                        mutable: true,
                        shared: false,
                    },
                    &ConstExpr::i32_const(blob.layout.stack_top as i32),
                );
                module.section(&gs);
            }
            Payload::ExportSection(r) => {
                let mut es = ExportSection::new();
                re(ur.parse_export_section(&mut es, r.clone()))?;
                for (rn, i) in &raw_entries {
                    es.export(&format!("__crm_{rn}"), ExportKind::Func, *i);
                }
                if opts.export_core {
                    for (rn, i) in &core_idx {
                        es.export(&format!("cr_{rn}"), ExportKind::Func, *i);
                    }
                }
                if opts.export_sp {
                    es.export("__crm_sp", ExportKind::Global, sp);
                }
                module.section(&es);
            }
            Payload::StartSection { .. } => unreachable!("refused above"),
            Payload::ElementSection(r) => {
                let mut el = wasm_encoder::ElementSection::new();
                re(ur.parse_element_section(&mut el, r.clone()))?;
                module.section(&el);
            }
            Payload::DataCountSection { .. } => {
                module.section(&DataCountSection {
                    count: user_data_count + blob_segments.len() as u32,
                });
            }
            Payload::CodeSectionStart { count, .. } => {
                code_count = *count;
            }
            Payload::CodeSectionEntry(body) => {
                pending_code_entries.push(body.clone());
                if pending_code_entries.len() as u32 == code_count {
                    saw_code = true;
                    let mut cs = CodeSection::new();
                    for b in &pending_code_entries {
                        re(ur.parse_function_body(&mut cs, b.clone()))?;
                    }
                    for &(k, f, _) in &pl.funcs {
                        let funcs = map.local_to_final(&pl.units[k].unit.name);
                        let mut br = BlobRemap {
                            funcs: &funcs,
                            sp,
                            bad: None,
                        };
                        cs.raw(&reencode_body(&pl.units[k].bodies[f as usize], &mut br)?);
                    }
                    cs.raw(&canon_body(no_canon));
                    for (r, _) in &wrap_list {
                        let e = blob.entry(r).unwrap().1;
                        cs.raw(&wrapper_body(e.arity, core_idx[r], canon, canon_inputs));
                    }
                    for (r, _) in &raw_list {
                        let e = blob.entry(r).unwrap().1;
                        cs.raw(&raw_entry_body(
                            e.arity,
                            core_idx[r],
                            canon,
                            crm_sp_global(&up),
                            blob.layout.stack_top,
                            canon_inputs,
                        ));
                    }
                    module.section(&cs);
                }
            }
            Payload::DataSection(r) => {
                saw_data = true;
                let mut ds = DataSection::new();
                re(ur.parse_data_section(&mut ds, r.clone()))?;
                for (off, bytes) in &blob_segments {
                    ds.active(0, &ConstExpr::i32_const(*off as i32), bytes.iter().copied());
                }
                module.section(&ds);
            }
            Payload::CustomSection(c) => {
                if c.name() == MAP_SECTION || c.name() == NOTICES_SECTION {
                    return Err(format!(
                        "the input already carries `{}` (spliced twice?)",
                        c.name()
                    ));
                }
                if c.name() == "name" {
                    re(ur.parse_custom_section(&mut module, c.clone()))?;
                } else {
                    module.section(&CustomSection {
                        name: c.name().into(),
                        data: c.data().into(),
                    });
                }
            }
            Payload::End(_) => {}
            other => {
                if let Some((id, range)) = other.as_section() {
                    module.section(&RawSection {
                        id,
                        data: &user[range],
                    });
                }
            }
        }
    }
    if !saw_code {
        return Err(
            "the module has no code section (a placeholder can only be called from code)".into(),
        );
    }
    if !saw_data && !blob_segments.is_empty() {
        let mut ds = DataSection::new();
        for (off, bytes) in &blob_segments {
            ds.active(0, &ConstExpr::i32_const(*off as i32), bytes.iter().copied());
        }
        module.section(&ds);
    }
    if !has_global_section && !global_done {
        return Err("internal: no slot found for the `__crm_sp` global section".into());
    }
    module.section(&CustomSection {
        name: MAP_SECTION.into(),
        data: map.to_json().into_bytes().into(),
    });
    if !matches!(mutant, Some(Mutant::OmitNotices)) {
        let text = blob.notices_for(spliced.iter().copied());
        module.section(&CustomSection {
            name: NOTICES_SECTION.into(),
            data: text.as_bytes().into(),
        });
    }
    Ok(module.finish())
}

// ------------------------------------------------------------------------------------- the store walk
/// The module facts `Operator::operator_arity` needs for the NON-control operators (calls read the
/// function's type; `call_indirect` its type index). The control operators are handled by the walk.
struct Arity<'a> {
    subs: &'a [wasmparser::SubType],
    funcs: &'a [u32],
}

impl wasmparser::ModuleArity for Arity<'_> {
    fn sub_type_at(&self, t: u32) -> Option<&wasmparser::SubType> {
        self.subs.get(t as usize)
    }
    fn tag_type_arity(&self, _: u32) -> Option<(u32, u32)> {
        None
    }
    fn type_index_of_function(&self, f: u32) -> Option<u32> {
        self.funcs.get(f as usize).copied()
    }
    fn func_type_of_cont_type(&self, _: &wasmparser::ContType) -> Option<&wasmparser::FuncType> {
        None
    }
    fn sub_type_of_ref_type(&self, _: &wasmparser::RefType) -> Option<&wasmparser::SubType> {
        None
    }
    fn control_stack_height(&self) -> u32 {
        0
    }
    fn label_block(&self, _: u32) -> Option<(wasmparser::BlockType, wasmparser::FrameKind)> {
        None
    }
}

/// For a memory WRITE, the depth (from the top of the operand stack, 1 = top) of its ADDRESS operand
/// and the static offset: a store's operands are `[addr, value]`, `memory.fill` / `memory.copy` /
/// `memory.init`'s are `[dest, value | src | src, n]`.
fn write_address_operand(op: &Operator<'_>) -> Option<(usize, u64)> {
    Some(match op {
        Operator::I32Store { memarg }
        | Operator::I64Store { memarg }
        | Operator::F32Store { memarg }
        | Operator::F64Store { memarg }
        | Operator::I32Store8 { memarg }
        | Operator::I32Store16 { memarg }
        | Operator::I64Store8 { memarg }
        | Operator::I64Store16 { memarg }
        | Operator::I64Store32 { memarg } => (2, memarg.offset),
        Operator::MemoryFill { .. } | Operator::MemoryCopy { .. } | Operator::MemoryInit { .. } => {
            (3, 0)
        }
        _ => return None,
    })
}

/// The effective addresses of every memory write in `body` whose ADDRESS operand is PROVABLY a constant:
/// the operand's stack slot was pushed by an `i32.const` and no instruction has consumed it since. The
/// walk is an abstract interpretation of the operand stack (one slot per value, `Some(c)` for an
/// `i32.const c`, `None` otherwise), with `operator_arity` for the plain operators and the control
/// operators handled structurally (a block's body starts on a fresh stack of its params; `end` restores
/// the outer stack plus the results; code after `br` / `return` / `unreachable` is skipped). It is SOUND
/// in the refusing direction: it never reports a value operand as an address, and on any operator it
/// cannot type it stops analysing the function (reports nothing more), so it can never refuse a correct
/// program. It is deliberately not complete (a constant routed through a local is not followed): computed
/// addresses are protected by construction (the pool and heap bases, checked by the caller).
fn constant_store_addresses(body: &FunctionBody<'_>, ar: &Arity<'_>) -> Vec<u64> {
    struct Frame {
        outer: Vec<Option<i32>>,
        params: usize,
        results: usize,
        outer_unreachable: bool,
        dead: bool,
    }
    let mut out = vec![];
    let Ok(mut ops) = body.get_operators_reader() else {
        return out;
    };
    let mut stack: Vec<Option<i32>> = vec![];
    let mut frames: Vec<Frame> = vec![];
    // `unreachable`: after a br/return/unreachable in THIS frame; `dead`: the frame itself began in
    // unreachable code (its writes can never execute: not reported)
    let (mut unreachable, mut dead) = (false, false);
    while !ops.eof() {
        let Ok(op) = ops.read() else {
            return out;
        };
        if let Some((depth, off)) = write_address_operand(&op) {
            if !unreachable && !dead && stack.len() >= depth {
                if let Some(c) = stack[stack.len() - depth] {
                    out.push(c as u32 as u64 + off);
                }
            }
        }
        match op {
            Operator::Block { blockty } | Operator::Loop { blockty } | Operator::If { blockty } => {
                let is_if = matches!(op, Operator::If { .. });
                let Some((p, r)) = wasmparser::ModuleArity::block_type_arity(ar, blockty) else {
                    return out;
                };
                let (p, r) = (p as usize, r as usize);
                if !unreachable {
                    let need = p + usize::from(is_if);
                    if stack.len() < need {
                        return out;
                    }
                    stack.truncate(stack.len() - need);
                }
                frames.push(Frame {
                    outer: std::mem::take(&mut stack),
                    params: p,
                    results: r,
                    outer_unreachable: unreachable,
                    dead,
                });
                dead = dead || unreachable;
                unreachable = false;
                stack = vec![None; p];
            }
            Operator::Else => {
                let Some(f) = frames.last() else {
                    return out;
                };
                stack = vec![None; f.params];
                unreachable = false;
            }
            Operator::End => {
                let Some(f) = frames.pop() else {
                    break; // the function's own `end`
                };
                stack = f.outer;
                stack.extend(std::iter::repeat_n(None, f.results));
                unreachable = f.outer_unreachable;
                dead = f.dead;
            }
            Operator::Br { .. }
            | Operator::BrTable { .. }
            | Operator::Return
            | Operator::Unreachable
            | Operator::ReturnCall { .. }
            | Operator::ReturnCallIndirect { .. }
            | Operator::Throw { .. }
            | Operator::Rethrow { .. }
            | Operator::ThrowRef => {
                unreachable = true;
                stack.clear();
            }
            Operator::Try { .. }
            | Operator::TryTable { .. }
            | Operator::Catch { .. }
            | Operator::CatchAll
            | Operator::Delegate { .. } => return out,
            _ if unreachable => {}
            Operator::BrIf { .. } => {
                if stack.pop().is_none() {
                    return out;
                }
            }
            Operator::I32Const { value } => stack.push(Some(value)),
            other => {
                let Some((p, q)) = other.operator_arity(ar) else {
                    return out;
                };
                if stack.len() < p as usize {
                    return out;
                }
                stack.truncate(stack.len() - p as usize);
                stack.extend(std::iter::repeat_n(None, q as usize));
            }
        }
    }
    out
}

/// Test hook (crm_test): the walk over every defined function of `bytes`.
#[doc(hidden)]
pub fn constant_store_addresses_of(bytes: &[u8]) -> Result<Vec<Vec<u64>>, String> {
    let up = parse_user(bytes)?;
    let mut subs = vec![];
    let mut fn_types: Vec<u32> = up.func_imports.iter().map(|(_, _, t)| *t).collect();
    let mut out = vec![];
    for p in &up.payloads {
        match p {
            Payload::TypeSection(r) => {
                for rg in r.clone().into_iter().flatten() {
                    subs.extend(rg.into_types());
                }
            }
            Payload::FunctionSection(r) => fn_types.extend(r.clone().into_iter().flatten()),
            _ => {}
        }
    }
    let ar = Arity {
        subs: &subs,
        funcs: &fn_types,
    };
    for p in &up.payloads {
        if let Payload::CodeSectionEntry(b) = p {
            out.push(constant_store_addresses(b, &ar));
        }
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------------- publish
/// Why [`publish`] refused a module. `artifact` holds the spliced bytes the gate rejected, and only for a test
/// mutant (`opts.mutant` is `Some`, which a release binary cannot set): the splice command writes them so a later
/// `--check` can inspect them. In production it is `None` and the bytes are dropped with the error.
#[derive(Debug, Clone)]
pub struct Rejected {
    /// true when the splice itself failed (no bytes were produced), false when the publish gate refused them
    pub at_splice: bool,
    pub problems: Vec<String>,
    pub artifact: Option<Vec<u8>>,
}

impl std::fmt::Display for Rejected {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        if self.at_splice {
            write!(f, "the splice failed: {}", self.problems.join("; "))
        } else {
            write!(f, "verify_final RED: {}", self.problems.join("; "))
        }
    }
}

impl std::error::Error for Rejected {}

/// THE publish authority: the splice (`finalize_with`), then the publish gate (`verify_final_with`) on its bytes.
/// Every driver (the scalar compile, the engine compile, `pyths splice`) publishes through this one function; the
/// returned [`FinalModule`] is the only form of the bytes a caller may write. Whether anything is spliced is
/// decided by the module's own placeholder imports, inside `finalize_with`: a module without one is returned
/// unchanged (the identity rule), and verified like any other.
pub fn publish(user: &[u8], blob: &Blob, opts: &Options) -> Result<FinalModule, Rejected> {
    publish_with_trailer(user, blob, opts, &[])
}

/// [`publish`], with `trailer` (whole sections, e.g. the engine's binding-inventory custom section) appended to the
/// spliced bytes BEFORE the publish gate runs: the gate runs once, on exactly the bytes the caller writes.
pub fn publish_with_trailer(
    user: &[u8],
    blob: &Blob,
    opts: &Options,
    trailer: &[u8],
) -> Result<FinalModule, Rejected> {
    let spliced = finalize_with(user, blob, opts).map_err(|e| Rejected {
        at_splice: true,
        problems: vec![e],
        artifact: None,
    })?;
    // #565 round 2 (sweep5b B1): the splice is the second emitter of the published bytes: it must carry EXACTLY the
    // codegen output's error-channel writes (each authorized per site at the codegen output, `err_ledger::check`)
    #[cfg(feature = "test-faults")]
    let spliced = crate::test_faults::fault_splice_adds_write(spliced);
    crate::err_ledger::same_writes(user, &spliced).map_err(|e| Rejected {
        at_splice: true,
        problems: vec![e],
        artifact: None,
    })?;
    let mut spliced = spliced;
    spliced.extend_from_slice(trailer);
    if publish_skips_verify() {
        return Ok(FinalModule::unverified_for_fault(spliced));
    }
    verify_final_with(&spliced, blob).map_err(|problems| Rejected {
        at_splice: false,
        problems,
        artifact: opts.mutant.is_some().then_some(spliced),
    })
}

/// The paired control of the publish gate (E2.1a): the spliced bytes are published WITHOUT `verify_final_with`.
#[cfg(feature = "test-faults")]
fn publish_skips_verify() -> bool {
    crate::test_faults::active().as_deref() == Some("publish_skips_verify")
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn publish_skips_verify() -> bool {
    false
}

impl FinalModule {
    /// The fault `publish_skips_verify` only: a `FinalModule` the gate never saw (its imports read, nothing checked).
    #[cfg(feature = "test-faults")]
    fn unverified_for_fault(bytes: Vec<u8>) -> FinalModule {
        let imports = parse_user(&bytes)
            .map(|u| {
                u.func_imports
                    .iter()
                    .map(|(m, f, _)| (m.clone(), f.clone()))
                    .collect()
            })
            .unwrap_or_default();
        FinalModule { bytes, imports }
    }
    #[cfg(not(feature = "test-faults"))]
    fn unverified_for_fault(_bytes: Vec<u8>) -> FinalModule {
        unreachable!("publish_skips_verify exists only in a test-faults build")
    }
}

// ------------------------------------------------------------------------------------------- verify
/// The publish gate with the EMBEDDED blob.
pub fn verify_final(bytes: &[u8]) -> Result<FinalModule, Vec<String>> {
    verify_final_with(bytes, Blob::embedded())
}

pub fn verify_final_with(bytes: &[u8], blob: &Blob) -> Result<FinalModule, Vec<String>> {
    let mut problems = vec![];
    let up = match parse_user(bytes) {
        Ok(u) => u,
        Err(e) => return Err(vec![e]),
    };
    let imports: Vec<(String, String)> = up
        .func_imports
        .iter()
        .map(|(m, f, _)| (m.clone(), f.clone()))
        .collect();
    // (a) no surviving placeholder
    for (m, f) in &imports {
        if m == PLACEHOLDER_MODULE {
            problems.push(format!("(a) a surviving placeholder import `{m}.{f}`"));
        }
    }
    let mut map_text = vec![];
    let mut notices = vec![];
    let mut bodies: Vec<std::ops::Range<usize>> = vec![];
    let mut fbodies: Vec<FunctionBody<'_>> = vec![];
    let mut data: Vec<(Option<u32>, usize, &[u8])> = vec![];
    let mut globals: Vec<(bool, ValType, Option<i32>)> = vec![];
    let mut func_types: Vec<u32> = vec![];
    let mut subs: Vec<wasmparser::SubType> = vec![];
    let mut heap_export: Option<u32> = None;
    for p in &up.payloads {
        match p {
            Payload::TypeSection(r) => {
                for rg in r.clone().into_iter().flatten() {
                    subs.extend(rg.into_types());
                }
            }
            Payload::ExportSection(r) => {
                for x in r.clone().into_iter().flatten() {
                    if x.kind == ExternalKind::Global && x.name == "__heap_ptr" {
                        heap_export = Some(x.index);
                    }
                }
            }
            Payload::CustomSection(c) if c.name() == MAP_SECTION => {
                map_text.push(String::from_utf8_lossy(c.data()).to_string())
            }
            Payload::CustomSection(c) if c.name() == NOTICES_SECTION => {
                notices.push(c.data().to_vec())
            }
            Payload::CodeSectionEntry(b) => {
                bodies.push(b.range());
                fbodies.push(b.clone());
            }
            Payload::FunctionSection(r) => {
                func_types = r.clone().into_iter().filter_map(|x| x.ok()).collect()
            }
            Payload::GlobalSection(r) => {
                for g in r.clone().into_iter().flatten() {
                    globals.push((
                        g.ty.mutable,
                        vt(g.ty.content_type).unwrap_or(ValType::I32),
                        const_i32(&g.init_expr),
                    ));
                }
            }
            Payload::DataSection(r) => {
                for d in r.clone().into_iter().flatten() {
                    match d.kind {
                        DataKind::Active {
                            memory_index,
                            offset_expr,
                        } => data.push((
                            const_i32(&offset_expr).map(|x| x as u32),
                            memory_index as usize,
                            d.data,
                        )),
                        DataKind::Passive => data.push((None, usize::MAX, d.data)),
                    }
                }
            }
            _ => {}
        }
    }
    let lay = &blob.layout;
    // layout-map invariants (XS-3 (d)), checked on every module (the gate reads the ONE map)
    let mut prev_end = lay.stack_top;
    for r in &lay.ranges {
        if r.start < lay.stack_top {
            problems.push(format!(
                "(d) {} range below `STACK_TOP` [{}, {}) < {}",
                r.name, r.start, r.end, lay.stack_top
            ));
        }
        if r.start < prev_end && r.end > r.start {
            problems.push(format!(
                "(d) ranges overlap: {} [{}, {}) starts below the previous end {prev_end}",
                r.name, r.start, r.end
            ));
        }
        prev_end = prev_end.max(r.end);
    }
    for (k, need) in &lay.needs {
        let want = (need + lay.margin).div_ceil(16) * 16;
        if lay.stack_top < want {
            problems.push(format!(
                "(d) `STACK_TOP` {} < align16(`{k}` {need} + margin {})",
                lay.stack_top, lay.margin
            ));
        }
    }
    if map_text.is_empty() {
        // nothing spliced: no notices section (a module with no routine carries none, U5)
        if !notices.is_empty() {
            problems.push("(c) a `pythscribe.notices` section without any spliced routine".into());
        }
        return if problems.is_empty() {
            Ok(FinalModule {
                bytes: bytes.to_vec(),
                imports,
            })
        } else {
            Err(problems)
        };
    }
    if map_text.len() > 1 {
        problems.push(format!("(b) {} `{MAP_SECTION}` sections", map_text.len()));
    }
    let map = match CrmMap::from_json(&map_text[0]) {
        Ok(m) => m,
        Err(e) => return Err(vec![format!("(b) {e}")]),
    };
    // A4-F: the reservation and the notices of the consumers this module splices
    let spliced = consumers_of(blob, &map.units);
    let reserve = lay.reserve_end(spliced.iter().copied());
    let n_imp = imports.len() as u32;
    let total = n_imp + bodies.len() as u32;
    let appended = map.funcs.len() as u32 + 1 + map.wrappers.len() as u32 + map.raw.len() as u32;
    if map.first + appended != total {
        problems.push(format!(
            "(b) the map covers [{}, {}) but the module has {} functions",
            map.first,
            map.first + appended,
            total
        ));
    }
    let body_of = |i: u32| -> Option<&[u8]> {
        bodies
            .get(i.checked_sub(n_imp)? as usize)
            .map(|r| &bytes[r.clone()])
    };
    // (b) every appended body == its blob body modulo the recorded remap
    let mut units: HashMap<String, UnitInfo<'_>> = HashMap::new();
    for un in &map.units {
        match blob.units.iter().find(|u| &u.name == un) {
            Some(u) => match parse_unit(u) {
                Ok(i) => {
                    units.insert(un.clone(), i);
                }
                Err(e) => problems.push(e),
            },
            None => problems.push(format!(
                "(b) the map names unit `{un}`, which the blob does not hold"
            )),
        }
    }
    for mf in &map.funcs {
        let Some(u) = units.get(&mf.unit) else {
            continue;
        };
        let funcs = map.local_to_final(&mf.unit);
        let mut br = BlobRemap {
            funcs: &funcs,
            sp: map.sp,
            bad: None,
        };
        let name = u.name_of(mf.local);
        match (u.bodies.get(mf.local as usize), body_of(mf.i)) {
            (Some(b), Some(have)) => match reencode_body(b, &mut br) {
                Ok(want) if want == have => {}
                Ok(_) => problems.push(format!(
                    "(b) `{name}` body differs from the blob (function {})",
                    mf.i
                )),
                Err(e) => problems.push(format!("(b) `{name}`: {e}")),
            },
            _ => problems.push(format!("(b) `{name}`: missing function {}", mf.i)),
        }
    }
    let core_of = |r: &str| -> Option<u32> {
        let (unit, e) = blob.entry(r)?;
        let u = units.get(&unit.name)?;
        let local = *u.exports.get(&e.symbol)?;
        map.local_to_final(&unit.name).get(&local).copied()
    };
    if body_of(map.canon) != Some(&canon_body(false)[..]) {
        problems.push(format!(
            "(b) the canonical-NaN function {} differs from the generated body",
            map.canon
        ));
    }
    for (r, i) in &map.wrappers {
        let want = blob
            .entry(r)
            .zip(core_of(r))
            .map(|((_, e), c)| wrapper_body(e.arity, c, map.canon, true));
        if want.as_deref() != body_of(*i) {
            problems.push(format!(
                "(b) the call-site wrapper of `cr_{r}` differs from the generated body"
            ));
        }
    }
    for (r, i) in &map.raw {
        let want = blob
            .entry(r)
            .zip(core_of(r))
            .map(|((_, e), c)| raw_entry_body(e.arity, c, map.canon, map.sp, lay.stack_top, true));
        if want.as_deref() != body_of(*i) {
            problems.push(format!("(b) the raw entry `__crm_{r}` differs from the generated body (its reset must store STACK_TOP {})", lay.stack_top));
        }
    }
    // A4-F: every recorded NUM entry index is its entry's spliced body
    for (e, i) in &map.num {
        let at = blob.entry_in("NUM", e).and_then(|(unit, ent)| {
            let u = units.get(&unit.name)?;
            let local = *u.exports.get(&ent.symbol)?;
            map.local_to_final(&unit.name).get(&local).copied()
        });
        if at != Some(*i) {
            problems.push(format!(
                "(b) the map's NUM entry `num_{e}` -> {i} is not the spliced body of that entry ({at:?})"
            ));
        }
    }
    // (c) notices present (≥ 1 routine appended) with exactly the generated content
    let want_notices = blob.notices_for(spliced.iter().copied());
    match notices.len() {
        1 if notices[0] == want_notices.as_bytes() => {}
        0 => problems
            .push("(c) `pythscribe.notices` is missing although routines were appended".into()),
        1 => problems
            .push("(c) `pythscribe.notices` content differs from the generated notices".into()),
        n => problems.push(format!("(c) {n} `pythscribe.notices` sections")),
    }
    // (d) the data at the layout map's addresses, nothing else in [0, SPLICE_END), the stack global
    let mut expected: Vec<(u32, &[u8], String)> = vec![];
    for un in &map.units {
        if let Some(u) = units.get(un) {
            for (o, d) in &u.data {
                expected.push((*o, d, un.clone()));
            }
        }
    }
    let mut matched = vec![false; data.len()];
    for (o, d, un) in &expected {
        let hit = data
            .iter()
            .position(|(off, mem, dd)| *off == Some(*o) && *mem == 0 && dd == d);
        match hit {
            Some(k) => matched[k] = true,
            None => {
                let same_bytes = data.iter().find(|(_, _, dd)| dd == d);
                let near = data
                    .iter()
                    .find(|(off, _, dd)| *off == Some(*o) && dd.len() == d.len());
                if let Some((Some(off), _, _)) = same_bytes {
                    problems.push(format!("(d) `{un}` data segment at {off}, expected {o}"));
                } else if let Some((_, _, dd)) = near {
                    let at = dd
                        .iter()
                        .zip(d.iter())
                        .position(|(a, b)| a != b)
                        .unwrap_or(0);
                    problems.push(format!(
                        "(d) `{un}` data segment differs at layout offset {}",
                        *o as usize + at
                    ));
                } else {
                    problems.push(format!("(d) `{un}` data segment at {o} is missing"));
                }
            }
        }
    }
    for (k, (off, mem, d)) in data.iter().enumerate() {
        if matched[k] {
            continue;
        }
        match off {
            Some(o) if *mem == 0 => {
                let end = *o as u64 + d.len() as u64;
                if !d.is_empty() && (*o as u64) < reserve as u64 && end > 0 {
                    problems.push(format!("(d) overlap: a non-spliced data segment [{o}, {end}) inside the reserved region [0, {reserve})"));
                }
            }
            None if *mem == usize::MAX => problems.push("(d) a passive data segment".into()),
            _ => problems.push("(d) a data segment with a non-constant offset".into()),
        }
    }
    match globals.get(map.sp.saturating_sub(up.n_global_imports) as usize) {
        Some((true, ValType::I32, Some(init))) if *init as u32 == lay.stack_top => {}
        Some((_, _, init)) => problems.push(format!(
            "(d) `__crm_sp` init {init:?}, expected i32.const STACK_TOP {}",
            lay.stack_top
        )),
        None => problems.push("(d) the stack global `__crm_sp` is missing".into()),
    }
    if up.has_start {
        problems.push("(d) the module has a start function".into());
    }
    // (d) the layout is protected BY CONSTRUCTION (r1 B1): codegen puts the string pool at SPLICE_END and the
    // heap at align8(SPLICE_END + pool), so every address a user function computes from the pool or from
    // `__alloc` lies above the region. The gate checks the three facts that construction rests on -- the
    // data segments (above), the heap base, the memory minimum -- and then flags a user store whose ADDRESS
    // operand is PROVABLY a constant inside [0, SPLICE_END) (`constant_store_addresses`: a stack-typed walk,
    // never "the const before the store", which is the VALUE operand of `addr; i32.const 3; i32.store`).
    match up.memory_min_pages {
        Some(p) if p * 65536 >= reserve as u64 => {}
        Some(p) => problems.push(format!(
            "(d) the memory minimum ({p} page(s)) does not cover the spliced region [0, {reserve})"
        )),
        None => problems.push("(d) the module defines no memory".into()),
    }
    if let Some(g) = heap_export {
        match g
            .checked_sub(up.n_global_imports)
            .and_then(|k| globals.get(k as usize))
        {
            Some((true, ValType::I32, Some(init))) if (*init as u32) >= reserve => {}
            Some((_, _, init)) => problems.push(format!(
                "(d) `__heap_ptr` init {init:?} is below the reserved end {reserve} (the heap would allocate inside the spliced region)"
            )),
            None => problems.push("(d) `__heap_ptr` is an imported or missing global".into()),
        }
    }
    let mut fn_types: Vec<u32> = up.func_imports.iter().map(|(_, _, t)| *t).collect();
    fn_types.extend(func_types.iter().copied());
    let ar = Arity {
        subs: &subs,
        funcs: &fn_types,
    };
    for (k, fb) in fbodies.iter().enumerate() {
        let fi = n_imp + k as u32;
        if fi >= map.first {
            break;
        }
        for a in constant_store_addresses(fb, &ar) {
            if a < reserve as u64 {
                problems.push(format!(
                    "(d) user function {fi} writes into the spliced region [0, {reserve}) at the constant address {a}"
                ));
            }
        }
    }
    if problems.is_empty() {
        Ok(FinalModule {
            bytes: bytes.to_vec(),
            imports,
        })
    } else {
        Err(problems)
    }
}
