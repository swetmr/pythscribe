//! Credible-compilation certificate for WASM AUTO-ROUTING ADMISSION
//! (verification extension, 2026-07-16 — the same Axon move as the
//! subscript-routing cert: validate *this* compilation, don't re-prove the
//! pass forever).
//!
//! Admission is decided in two layers and SETTLED by codegen: `analyze_module`
//! (crates/pyths_hir) admits a function iff (a) its boundary types are
//! WASM-representable (`is_wasm_eligible` on every param + the return) and
//! (b) its body lies in the WASM-compatible fragment (`check_body`); then
//! `codegen_wasm` DEMOTES functions its typed phase refuses (`refuse_at_emit`
//! drain), that emit invalid WASM (#364), or that call a demoted function
//! (the settle-call fixpoint). **The certificate is built from the SETTLED
//! admitted set — the post-drain analysis `codegen_wasm_from` ships — never
//! from the pre-codegen analysis (#562: a certificate built before the drain
//! claimed functions that were then demoted; 40 corpus modules were pinned
//! RED).** There is ONE constructor, [`certificate_from_analysis`], and ONE
//! authority for its input: the analysis the emitted module was produced
//! from (`WasmCodegenOutput::certificate`). [`check_certificate`]
//! independently re-runs the shipped driver and cross-checks the emitted
//! WASM artifact.
//!
//! ## What this certificate establishes (SOUNDNESS, not completeness)
//!
//! For every function the compiler admitted:
//!   0. **Admission re-derivation** — `check_certificate` independently re-runs
//!      the REAL decision procedure — the shipped driver `codegen_wasm`, i.e.
//!      `analyze_module` PLUS codegen's demotion drain — on the module and
//!      confirms the certificate's admitted/rejected verdicts — INCLUDING
//!      body-fragment membership and the typed/validity demotions — match. A
//!      record that claims `admitted: true` for a function whose body is NOT in
//!      the WASM fragment, whose boundary the rule rejects, or that codegen
//!      demoted (#562) is caught here. This is the validate-a-posteriori move
//!      (CompCert §4.2) applied to the WHOLE admission verdict, not just the
//!      boundary half — see "trust boundary" below for exactly what this does
//!      and does not buy.
//!   1. **Boundary re-check** — re-applies `is_wasm_eligible` to the recorded
//!      param/return types; any admitted type the rule rejects is a
//!      violation (catches over-admission at the boundary).
//!   2. **Lowering soundness** — every admitted boundary type must have a
//!      concrete WASM lowering (`to_wasm_type(ty).is_some()`). This is the
//!      invariant whose violation (admitting `Optional`, which has no
//!      lowering) previously PANICKED codegen at `emit.rs`'s
//!      `to_wasm_type(ty).unwrap()`. Its general form is proved in Lean as
//!      `wasm_admission_sound`.
//!   3. **Artifact consistency** — the emitted `.wasm` must export a function
//!      for every admitted name, and must NOT export any function the
//!      certificate records as rejected. Binds the decision to the real
//!      artifact (mirrors the subscript cert's JS call-site counts).
//!   4. **Capability certificate** (v0.2.10 §A.3, review A9) — the emitted
//!      `.wasm`'s IMPORT section is empty or lists only entries on the ONE
//!      published allowlist of pure helpers ([`KERNEL_IMPORT_ALLOWLIST`]: the
//!      `math.*` f64 functions, exact signature). Such a kernel cannot reach
//!      the network, the file system, the clock, randomness or a secret. The
//!      compile path runs the same check on EVERY emitted module
//!      ([`certify_kernel_imports`]), not only under `--emit-cert`.
//!
//! This is **NOT**: completeness (we do not claim we admit everything
//! admissible), nor value-equivalence (we do not claim the JS and WASM
//! lowerings compute the same value). The point is narrow and honest:
//! **nothing outside the admitted fragment, and nothing that lacks a WASM
//! boundary representation, ever gets admitted.**
//!
//! ## What this certificate does NOT catch — and where each IS caught
//!
//! A clean admission certificate is emphatically NOT a proof that the emitted
//! WASM body computes the right value. The value/safety defect classes flagged
//! against the WASM backend (the "CRIT-A6" cluster) are OUT OF SCOPE here and
//! are covered by other, named layers — do not read a green cert as covering
//! them:
//!   - **Out-of-bounds list reads** (`get([7], 1)` with no `IndexError`) —
//!     covered by the Lean bounds proofs `slice_walk_inbounds` /
//!     `getIndex_inbounds` (TRUST.md "Slice-family clamping totality" /
//!     "Scalar index-normalization safety") and the per-compilation
//!     `scratch_non_interference` `debug_assert`.
//!   - **Raw `f64.div` for `/` / `//` (`1.0/0.0` → `inf`, truncating floor)** —
//!     covered by the wave-8 (`preservationWasm`) and wave-12
//!     (`wasmFdiv_floor_correct` / `wasmMod_floor_correct`) VALUE theorems and
//!     the Livermore three-backend differential.
//!   - **`i64` → `Number` dict precision loss / missing-key → 0** — covered by
//!     the return-type scalar restriction (#364: non-scalar returns stay on JS)
//!     and the differential corpus.
//!   - **Undefined marshallers for dict/tuple/callable boundaries** — made
//!     impossible at admission by the boundary rule (those shapes are
//!     `is_wasm_eligible = false`, witnessed for every shape in
//!     `admission_table`) and by the #364 scalar-return restriction.
//!
//! In short: value correctness is the differential + Livermore-WASM oracle
//! layer's job and the WASM VALUE preservation theorems' job; THIS certificate
//! is the admission-boundary gate only.
//!
//! ## Honest trust boundary
//!
//! Body-fragment MEMBERSHIP is now RE-DERIVED per compilation (point 0), so the
//! recorded `body_in_fragment` flag is checked, not trusted: a tampered or
//! drifted certificate cannot admit a function whose body the analyzer rejects.
//! What remains trusted is (a) the `check_body` IMPLEMENTATION itself —
//! re-running the same analyzer catches certificate tampering and
//! build-vs-codegen drift, but not a bug SHARED by both runs (a genuinely
//! independent second fragment checker would be a re-implementation, deferred);
//! and (b), explicitly, the VALUE-equivalence of the lowering, which stays with
//! the differential + Livermore-WASM oracle layers per the section above. The
//! boundary rules are machine-checked in Lean (`WasmAdmission`); the two Rust
//! functions (`is_wasm_eligible`, `to_wasm_type`) are bound to their Lean twins
//! by `verification/wasm-admission-table.txt`.
//!
//! Paper note: this result (WASM-admission soundness certificate + the Lean
//! `wasm_admission_sound` theorem) extends the machine-checked-routing story
//! past subscript lowering and slots into the verified-compilation preprint
//! (see the project's published paper).

use std::fmt::Write as _;

use pyths_hir::{is_wasm_eligible, WasmAnalysis};
use pyths_syntax::ast::Module;
use pyths_types::types::Type;

use crate::types::to_wasm_type;

/// One recorded admission decision (a certificate entry).
#[derive(Debug, Clone)]
pub struct AdmissionRecord {
    pub name: String,
    /// Boundary parameter types (the evidence the boundary rule ran on).
    pub params: Vec<(String, Type)>,
    /// Declared return type (`Void` when the annotation was absent).
    pub return_type: Type,
    /// Was the function admitted to WASM lowering?
    pub admitted: bool,
    /// Body-fragment evidence from `analyze_module::check_body` (trusted).
    /// Always `true` for an admitted function (admission requires it); kept
    /// on rejected records as `false` for the artifact cross-check.
    pub body_in_fragment: bool,
}

/// The per-module WASM-admission certificate.
#[derive(Debug, Default, Clone)]
pub struct Certificate {
    pub funcs: Vec<AdmissionRecord>,
}

impl Certificate {
    /// The names admitted to WASM.
    pub fn admitted_names(&self) -> Vec<&str> {
        self.funcs
            .iter()
            .filter(|f| f.admitted)
            .map(|f| f.name.as_str())
            .collect()
    }

    /// Serialize as JSON (dependency-free, hand-rolled — the format is flat
    /// and fully under our control, exactly like the subscript cert).
    pub fn to_json(&self) -> String {
        let mut out = String::from("{\n  \"pass\": \"wasm-admission\",\n  \"funcs\": [\n");
        for (i, f) in self.funcs.iter().enumerate() {
            let params: Vec<String> = f
                .params
                .iter()
                .map(|(n, t)| format!("{{\"name\": \"{}\", \"ty\": \"{}\"}}", n, t))
                .collect();
            let _ = writeln!(
                out,
                "    {{\"name\": \"{}\", \"admitted\": {}, \"body_in_fragment\": {}, \"return\": \"{}\", \"params\": [{}]}}{}",
                f.name,
                f.admitted,
                f.body_in_fragment,
                f.return_type,
                params.join(", "),
                if i + 1 == self.funcs.len() { "" } else { "," }
            );
        }
        out.push_str("  ]\n}\n");
        out
    }

    /// [`Certificate::to_json`] plus the module's certified import section
    /// (point 4, the capability certificate) as the `"capability"` key.
    pub fn to_json_with_capability(&self, capability: &ImportCertificate) -> String {
        let base = self.to_json();
        let body = base
            .strip_suffix("\n}\n")
            .expect("to_json ends with the closing brace");
        format!("{body},\n  \"capability\": {}\n}}\n", capability.to_json())
    }
}

/// Build the admission certificate for a module by running the REAL emit-path
/// decision procedure — the shipped driver `codegen_wasm`, whose SETTLED
/// (post-drain) analysis is the one authority (#562). Convenience over
/// `codegen_wasm(module).certificate`; the CLI uses the output's field directly
/// so the certificate and the written `.wasm` come from the SAME compilation.
pub fn build_certificate(module: &Module) -> Certificate {
    crate::codegen_wasm(module).certificate
}

/// THE certificate constructor: records the admitted/rejected verdicts of
/// `analysis`. `codegen_wasm_from` calls it on the analysis it emits the
/// shipped module from, AFTER every demotion (typed-phase refusals, #364
/// invalid-module fallback, the settle-call fixpoint). Calling it on the
/// PRE-drain `analyze_module` result is the #562 mistake: that certificate
/// claims functions the build later demoted, and `check_certificate` rejects
/// it (the paired control in `tests/cert_post_drain_562.rs`).
pub fn certificate_from_analysis(analysis: &WasmAnalysis) -> Certificate {
    let mut funcs = Vec::new();

    // Admitted functions carry their boundary types + a proven-in-fragment body.
    let mut ordered: Vec<_> = analysis.eligible.values().cloned().collect();
    ordered.sort_by(|a, b| a.name.cmp(&b.name));
    for info in ordered {
        funcs.push(AdmissionRecord {
            name: info.name,
            params: info.params,
            return_type: info.return_type,
            admitted: true,
            body_in_fragment: true,
        });
    }

    // Rejected functions (the analysis's own rejections AND codegen's demotions,
    // which `demote` appends to the same list): name only (types not needed for
    // the "not exported" cross-check). Sorted + deduplicated for deterministic
    // output.
    let mut rejected: Vec<String> = analysis
        .rejected
        .iter()
        .map(|(n, _)| n.clone())
        .filter(|n| !analysis.eligible.contains_key(n))
        .collect();
    rejected.sort();
    rejected.dedup();
    for name in rejected {
        funcs.push(AdmissionRecord {
            name,
            params: Vec::new(),
            return_type: Type::Void,
            admitted: false,
            body_in_fragment: false,
        });
    }

    Certificate { funcs }
}

/// Return type is representable iff it lowers OR is a no-value return.
fn return_representable(ty: &Type) -> bool {
    matches!(ty, Type::NoneType | Type::Void) || to_wasm_type(ty).is_some()
}

/// Independent validation of a certificate against the module and the emitted
/// WASM binary.
///
/// Returns a list of human-readable violations (empty = accepted).
pub fn check_certificate(cert: &Certificate, wasm: &[u8], module: &Module) -> Vec<String> {
    let mut violations = Vec::new();

    // (0) Admission re-derivation — validate-a-posteriori over the WHOLE verdict
    // (boundary + body-fragment membership + codegen's demotions), not just the
    // boundary half. Re-run the SAME decision procedure that produced the shipped
    // module — `codegen_wasm`, i.e. `analyze_module` followed by the demotion
    // drain (#562) — and confirm the certificate's admitted/rejected sets match
    // its SETTLED admitted set. This is what moves `body_in_fragment` out of the
    // trust boundary (see module header): a certificate that records
    // `admitted: true` for a body the analyzer rejects, or for a function codegen
    // demoted, is caught here. Trusted still: the `check_body` implementation
    // itself and the drain (a shared-code bug survives), and lowering
    // VALUE-equivalence (the differential's job).
    let settled = crate::codegen_wasm(module);
    let settled_admit = |name: &str| settled.compiled_functions.iter().any(|n| n == name);
    for f in &cert.funcs {
        let rederived_admit = settled_admit(&f.name);
        if f.admitted && !rederived_admit {
            violations.push(format!(
                "function `{}`: certificate records ADMITTED but re-derivation from the \
                 module does not admit it (boundary rejected, body not in the WASM \
                 fragment, or demoted by codegen's typed/validity drain) — \
                 body-in-fragment evidence is checked, not trusted",
                f.name
            ));
        }
        if !f.admitted && rederived_admit {
            violations.push(format!(
                "function `{}`: certificate records REJECTED but re-derivation admits it",
                f.name
            ));
        }
    }
    // The certificate must not silently OMIT an admitted function.
    for name in &settled.compiled_functions {
        if !cert.funcs.iter().any(|f| &f.name == name && f.admitted) {
            violations.push(format!(
                "function `{}`: re-derivation admits it but the certificate does not record \
                 it as admitted",
                name
            ));
        }
    }

    for f in &cert.funcs {
        if !f.admitted {
            continue;
        }
        // (1) Boundary re-check + (2) lowering soundness for each param.
        for (pname, ty) in &f.params {
            if !is_wasm_eligible(ty) {
                violations.push(format!(
                    "function `{}`: admitted but param `{}` has boundary type `{}` \
                     which the admission rule rejects",
                    f.name, pname, ty
                ));
            }
            if to_wasm_type(ty).is_none() {
                violations.push(format!(
                    "function `{}`: admitted but param `{}` boundary type `{}` has \
                     NO WASM lowering (to_wasm_type = None) — codegen would panic",
                    f.name, pname, ty
                ));
            }
        }
        // Return type.
        if !return_representable(&f.return_type) {
            violations.push(format!(
                "function `{}`: admitted but return type `{}` has no WASM lowering",
                f.name, f.return_type
            ));
        }
        // (evidence consistency) an admitted function must carry the body flag.
        if !f.body_in_fragment {
            violations.push(format!(
                "function `{}`: admitted without body-in-fragment evidence",
                f.name
            ));
        }
    }

    // (3) Artifact consistency. An empty WASM binary means nothing was
    // admitted (codegen emits no module) — nothing to cross-check.
    if wasm.is_empty() {
        if !cert.admitted_names().is_empty() {
            violations.push(format!(
                "certificate admits {} function(s) but the emitted WASM is empty",
                cert.admitted_names().len()
            ));
        }
        return violations;
    }

    match parse_wasm_func_exports(wasm) {
        Some(exports) => {
            for f in &cert.funcs {
                if f.admitted && !exports.iter().any(|e| e == &f.name) {
                    violations.push(format!(
                        "function `{}`: admitted but absent from the emitted WASM exports",
                        f.name
                    ));
                }
                if !f.admitted && exports.iter().any(|e| e == &f.name) {
                    violations.push(format!(
                        "function `{}`: recorded as REJECTED but present in the emitted WASM exports",
                        f.name
                    ));
                }
            }
        }
        None => violations
            .push("could not parse the WASM export section from the emitted binary".to_string()),
    }

    // (4) Capability certificate (A.3 / review A9): the IMPORT section is empty or
    // lists only entries on the published pure-helper allowlist. Same authority as
    // the compile path's `certify_kernel_imports`.
    // Name the kernels the module actually exports (an admitted name codegen
    // later demoted is not in this module).
    let exported = parse_wasm_func_exports(wasm).unwrap_or_default();
    let kernels: Vec<&str> = cert
        .admitted_names()
        .into_iter()
        .filter(|n| exported.iter().any(|e| e == n))
        .collect();
    violations.extend(check_import_section_against(
        wasm,
        &kernels,
        KERNEL_IMPORT_ALLOWLIST,
    ));

    violations
}

// ---------------------------------------------------------------------------
// (4) The capability certificate — v0.2.10 §A.3 "capability certificate"
// (review A9). A WebAssembly module can call only the functions its import
// section names, so the import section IS the kernel's capability set. The
// certificate: the emitted module's import section is EMPTY or lists only
// entries on ONE published allowlist of pure helpers with no I/O. Such a
// kernel cannot reach the network, the file system, the clock, a source of
// randomness or a secret. An unexpected import is RED: a build error naming
// the import and the kernel(s) in the module.
//
// Granularity: WASM grants imports to the module instance, so the certificate
// is per MODULE and names every kernel in it (the pip `@wasm` build compiles
// one kernel per module). The certified bytes are the compiler-emitted module;
// a later optimizer pass is not re-certified (binaryen only removes imports;
// the server runtime's link-time sandbox refuses anything beyond `math.*`).
// ---------------------------------------------------------------------------

/// One entry of the published kernel import allowlist: a FUNCTION import
/// `module.name` of exact signature `(f64 × arity) -> f64`, and why it is pure.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AllowedImport {
    pub module: &'static str,
    pub name: &'static str,
    /// Number of `f64` parameters; the single result is `f64`.
    pub arity: u32,
    /// Why the helper is pure: no network, file system, clock, randomness or secrets.
    pub why_pure: &'static str,
}

const PURE_MATH_1: &str = "deterministic total function of one f64 (ECMAScript Math.<fn> in the \
     glue, pythscribe/runtime/_jsmath.py on the server); no state, no host object, no I/O";
const PURE_MATH_2: &str = "deterministic total function of two f64 (ECMAScript Math.<fn> in the \
     glue, pythscribe/runtime/_jsmath.py on the server); no state, no host object, no I/O";

/// Identifier of the allowlist below, recorded in the certificate evidence.
pub const KERNEL_IMPORT_ALLOWLIST_ID: &str = "pure-math-f64.v1";

/// THE published allowlist of pure kernel imports (the ONE list). Every entry
/// is a `math.*` function the codegen can lower (`emit.rs::MATH_FUNCTIONS`;
/// binding test `tests/capability_cert.rs`), bound to a pure f64 function by
/// both hosts. Deliberately NOT here: the `__dict.*` handle-table helpers
/// (I/O-free but stateful host-heap objects the server runtime refuses, and
/// unreachable under today's admission) — a module importing them is RED.
pub const KERNEL_IMPORT_ALLOWLIST: &[AllowedImport] = &[
    AllowedImport {
        module: "math",
        name: "sqrt",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "sin",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "cos",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "tan",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "asin",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "acos",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "atan",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "log",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "log2",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "log10",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "exp",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "ceil",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "floor",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "fabs",
        arity: 1,
        why_pure: PURE_MATH_1,
    },
    AllowedImport {
        module: "math",
        name: "atan2",
        arity: 2,
        why_pure: PURE_MATH_2,
    },
    AllowedImport {
        module: "math",
        name: "pow",
        arity: 2,
        why_pure: PURE_MATH_2,
    },
];

/// One entry of an emitted module's import section, as read from the bytes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ImportEntry {
    pub module: String,
    pub name: String,
    /// `func(<params>)-><results>` for a function import (wasm value-type
    /// spellings), else `table` / `memory` / `global` / `tag`.
    pub ty: String,
    /// `Some(n)` for a function import `(f64 × n) -> f64`; `None` for any
    /// other shape (which therefore never matches an allowlist entry).
    f64_arity: Option<u32>,
}

/// The certified import section of one emitted module (the evidence).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ImportCertificate {
    pub imports: Vec<ImportEntry>,
}

impl ImportCertificate {
    /// The certificate as a JSON object (hand-rolled like `Certificate::to_json`).
    pub fn to_json(&self) -> String {
        let imports: Vec<String> = self
            .imports
            .iter()
            .map(|i| {
                format!(
                    "{{\"module\": \"{}\", \"name\": \"{}\", \"type\": \"{}\"}}",
                    json_escape(&i.module),
                    json_escape(&i.name),
                    json_escape(&i.ty)
                )
            })
            .collect();
        format!(
            "{{\"allowlist\": \"{}\", \"certified\": \"import section {} -- cannot reach the network, the file system, the clock, randomness or a secret\", \"imports\": [{}]}}",
            KERNEL_IMPORT_ALLOWLIST_ID,
            if self.imports.is_empty() {
                "empty"
            } else {
                "lists only allowlisted pure helpers"
            },
            imports.join(", ")
        )
    }
}

fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

fn valtype_name(v: &wasmparser::ValType) -> String {
    match v {
        wasmparser::ValType::I32 => "i32".into(),
        wasmparser::ValType::I64 => "i64".into(),
        wasmparser::ValType::F32 => "f32".into(),
        wasmparser::ValType::F64 => "f64".into(),
        wasmparser::ValType::V128 => "v128".into(),
        wasmparser::ValType::Ref(r) => format!("{r}"),
    }
}

/// Read the import section of a WASM module (fail closed: `Err` on any
/// malformation, never a partial list). An empty byte string (no module was
/// emitted) has no imports.
pub fn parse_wasm_imports(bytes: &[u8]) -> Result<Vec<ImportEntry>, String> {
    use wasmparser::{Parser, Payload, TypeRef};
    if bytes.is_empty() {
        return Ok(Vec::new());
    }
    let mut func_types: Vec<wasmparser::FuncType> = Vec::new();
    let mut out = Vec::new();
    for payload in Parser::new(0).parse_all(bytes) {
        match payload.map_err(|e| e.to_string())? {
            Payload::TypeSection(reader) => {
                for ty in reader.into_iter_err_on_gc_types() {
                    func_types.push(ty.map_err(|e| e.to_string())?);
                }
            }
            Payload::ImportSection(reader) => {
                for imp in reader {
                    let imp = imp.map_err(|e| e.to_string())?;
                    let (ty, f64_arity) = match imp.ty {
                        TypeRef::Func(idx) => {
                            let ft = func_types.get(idx as usize).ok_or_else(|| {
                                format!(
                                    "import `{}.{}` names missing type {idx}",
                                    imp.module, imp.name
                                )
                            })?;
                            let ps: Vec<String> = ft.params().iter().map(valtype_name).collect();
                            let rs: Vec<String> = ft.results().iter().map(valtype_name).collect();
                            let all_f64 =
                                ft.params().iter().all(|p| *p == wasmparser::ValType::F64)
                                    && ft.results() == [wasmparser::ValType::F64];
                            (
                                format!("func({})->({})", ps.join(","), rs.join(",")),
                                all_f64.then_some(ft.params().len() as u32),
                            )
                        }
                        TypeRef::Table(_) => ("table".to_string(), None),
                        TypeRef::Memory(_) => ("memory".to_string(), None),
                        TypeRef::Global(_) => ("global".to_string(), None),
                        TypeRef::Tag(_) => ("tag".to_string(), None),
                    };
                    out.push(ImportEntry {
                        module: imp.module.to_string(),
                        name: imp.name.to_string(),
                        ty,
                        f64_arity,
                    });
                }
            }
            _ => {}
        }
    }
    Ok(out)
}

/// The core of the capability certificate, parameterised by the allowlist (the
/// allowlist-is-load-bearing control drops one entry). Production callers use
/// [`certify_kernel_imports`] / [`check_certificate`], which pass the published
/// [`KERNEL_IMPORT_ALLOWLIST`]. Returns violations (empty = certified).
pub fn check_import_section_against(
    wasm: &[u8],
    kernels: &[&str],
    allowlist: &[AllowedImport],
) -> Vec<String> {
    let who = if kernels.is_empty() {
        "the emitted WASM module".to_string()
    } else {
        format!(
            "kernel(s) {}",
            kernels
                .iter()
                .map(|k| format!("`{k}`"))
                .collect::<Vec<_>>()
                .join(", ")
        )
    };
    match parse_wasm_imports(wasm) {
        Err(e) => vec![format!(
            "capability certificate: could not read the import section of {who}: {e}"
        )],
        Ok(imports) => imports
            .iter()
            .filter(|i| !is_crm_placeholder(i))
            .filter(|i| {
                !allowlist.iter().any(|a| {
                    a.module == i.module && a.name == i.name && i.f64_arity == Some(a.arity)
                })
            })
            .map(|i| {
                format!(
                    "capability certificate: {who} imports `{}.{}` ({}), which is not on the \
                     published pure-helper allowlist `{}` -- a WASM kernel may import only \
                     I/O-free math helpers (no network, file system, clock, randomness or \
                     secrets); refused",
                    i.module, i.name, i.ty, KERNEL_IMPORT_ALLOWLIST_ID
                )
            })
            .collect(),
    }
}

/// #534: a CORE-MATH placeholder import `pythscribe:crm.cr_<f>` (f64^arity -> f64) of a routine in the
/// blob is NOT a host import: it is pipeline-internal, `crm::finalize` replaces it by the in-module
/// routine and `crm::verify_final` refuses any that survives. So it is neither a violation nor part of
/// the certified import section (which lists what the FINAL module imports). Any other name under the
/// placeholder module, or a wrong signature, stays a violation.
pub fn is_crm_placeholder(i: &ImportEntry) -> bool {
    i.module == crate::crm::PLACEHOLDER_MODULE
        && (i.name.strip_prefix("cr_").is_some_and(|f| {
            crate::crm::CRM_ROUTINES.contains(&f)
                && i.f64_arity == crate::emit::math_function_arity(f)
        }) || is_i32_placeholder(i, "num_", "NUM")
            || is_i32_placeholder(i, "ucd_", "UCD"))
}

/// A.4 A4-F / MU3 3.2: a placeholder `pythscribe:crm.<prefix><entry>` (i32^arity -> i32, the recipe arity) of an entry
/// in the blob's `consumer` namespace (the NUM codec, the UCD helpers): pipeline-internal like a CORE-MATH placeholder
/// (`crm::finalize` replaces it by the spliced entry, or refuses it; `crm::verify_final` refuses any that survives).
/// Any other name under the prefix, or another signature, stays a violation.
pub fn is_i32_placeholder(i: &ImportEntry, prefix: &str, consumer: &str) -> bool {
    i.module == crate::crm::PLACEHOLDER_MODULE
        && i.name.strip_prefix(prefix).is_some_and(|e| {
            crate::crm::Blob::embedded()
                .entry_in(consumer, e)
                .is_some_and(|(_, ent)| {
                    let ps = vec!["i32"; ent.arity as usize].join(",");
                    i.ty == format!("func({ps})->(i32)")
                })
        })
}

/// The compile path's capability certificate for one emitted module: `Ok`
/// with the certified import section, or `Err` with every violation (one per
/// line). The SAME check `check_certificate` runs (point 4).
pub fn certify_kernel_imports(wasm: &[u8], kernels: &[&str]) -> Result<ImportCertificate, String> {
    let violations = check_import_section_against(wasm, kernels, KERNEL_IMPORT_ALLOWLIST);
    if !violations.is_empty() {
        return Err(violations.join("\n"));
    }
    Ok(ImportCertificate {
        imports: parse_wasm_imports(wasm)
            .map_err(|e| e.to_string())?
            .into_iter()
            .filter(|i| !is_crm_placeholder(i))
            .collect(),
    })
}

// ---------------------------------------------------------------------------
// Minimal, dependency-free WASM export-section reader.
//
// The cert module ships in `src/` where `wasmparser` is a dev-only dependency,
// so we hand-roll the tiny scan we need (mirrors cert.rs's "dependency-free,
// hand-rolled" philosophy). Returns the names of Func-kind exports, or `None`
// on any malformation (the checker then reports it rather than trusting a
// partial parse).
// ---------------------------------------------------------------------------

/// Decode an unsigned LEB128 at `*pos`, advancing it. `None` on overrun.
fn read_uleb(bytes: &[u8], pos: &mut usize) -> Option<u64> {
    let mut result: u64 = 0;
    let mut shift = 0u32;
    loop {
        let b = *bytes.get(*pos)?;
        *pos += 1;
        result |= u64::from(b & 0x7f) << shift;
        if b & 0x80 == 0 {
            return Some(result);
        }
        shift += 7;
        if shift >= 64 {
            return None;
        }
    }
}

/// Parse the names of all Func-kind (`0x00`) exports from a WASM module.
pub fn parse_wasm_func_exports(bytes: &[u8]) -> Option<Vec<String>> {
    // Header: magic "\0asm" (0x00 0x61 0x73 0x6d) + version 1.
    if bytes.len() < 8 || &bytes[0..4] != b"\0asm" {
        return None;
    }
    let mut pos = 8usize;
    while pos < bytes.len() {
        let section_id = *bytes.get(pos)?;
        pos += 1;
        let section_len = read_uleb(bytes, &mut pos)? as usize;
        let section_end = pos.checked_add(section_len)?;
        if section_end > bytes.len() {
            return None;
        }
        if section_id == 7 {
            // Export section: vec(export). export = name:byte-vec, kind:u8, idx:uleb.
            let mut names = Vec::new();
            let count = read_uleb(bytes, &mut pos)?;
            for _ in 0..count {
                let name_len = read_uleb(bytes, &mut pos)? as usize;
                let name_end = pos.checked_add(name_len)?;
                if name_end > section_end {
                    return None;
                }
                let name = std::str::from_utf8(&bytes[pos..name_end]).ok()?.to_string();
                pos = name_end;
                let kind = *bytes.get(pos)?;
                pos += 1;
                let _idx = read_uleb(bytes, &mut pos)?;
                if kind == 0x00 {
                    names.push(name);
                }
            }
            return Some(names);
        }
        pos = section_end;
    }
    // No export section at all — a module with no exports.
    Some(Vec::new())
}

// ---------------------------------------------------------------------------
// Decision table — the Rust<->Lean binding surface (mirrors cert.rs's
// `decision_table` + verification/route-table.txt). Enumerates BOTH shipping
// boundary functions — `is_wasm_eligible` and `to_wasm_type(_).is_some()` —
// over every boundary-type SHAPE up to a bounded nesting depth, and prints
// `shape -> <elig-bit> <lower-bit>`. The committed fixture
// verification/wasm-admission-table.txt is compared against this from Rust
// (`cargo test wasm_admission_table_matches_committed_fixture`) AND from Lean
// (`expanddiff --check-wasm-admission-table`); either side changing a rule
// breaks its own gate. Every row also WITNESSES the soundness invariant
// finitely: no row has elig=1, lower=0.
// ---------------------------------------------------------------------------

/// The leaf-type alphabet, in table order. Chosen to hit every match arm of
/// `is_wasm_eligible` / `to_wasm_type`: eligible primitives, the top-level
/// `any`/`none`/`void`/`named` rejects, and (as a collection element) the
/// `any`-accepted-inside path.
fn base_alphabet() -> Vec<(&'static str, Type)> {
    vec![
        ("int", Type::Int),
        ("float", Type::Float),
        ("bool", Type::Bool),
        ("str", Type::Str),
        ("none", Type::NoneType),
        ("any", Type::Any),
        ("void", Type::Void),
        ("named", Type::Named("T".to_string())),
    ]
}

fn bit(b: bool) -> char {
    if b {
        '1'
    } else {
        '0'
    }
}

/// Emit `<name> -> <elig> <lower>\n` for a concrete boundary type.
fn row(out: &mut String, name: &str, ty: &Type) {
    let elig = is_wasm_eligible(ty);
    let lower = to_wasm_type(ty).is_some();
    let _ = writeln!(out, "{} -> {} {}", name, bit(elig), bit(lower));
}

/// The full boundary-admission decision table. Byte-identical to the Lean
/// `wasmAdmissionTable` (same loop order, same shape names).
pub fn admission_table() -> String {
    let base = base_alphabet();
    let mut out = String::new();

    // 1. Leaves.
    for (an, at) in &base {
        row(&mut out, an, at);
    }
    // 2. list<a>
    for (an, at) in &base {
        row(
            &mut out,
            &format!("list<{an}>"),
            &Type::List(Box::new(at.clone())),
        );
    }
    // 3. set<a>
    for (an, at) in &base {
        row(
            &mut out,
            &format!("set<{an}>"),
            &Type::Set(Box::new(at.clone())),
        );
    }
    // 4. opt<a>  (Optional — witnesses elig=0, lower=0 for every a post-fix)
    for (an, at) in &base {
        row(
            &mut out,
            &format!("opt<{an}>"),
            &Type::Optional(Box::new(at.clone())),
        );
    }
    // 5. dict<a,b>
    for (an, at) in &base {
        for (bn, bt) in &base {
            row(
                &mut out,
                &format!("dict<{an},{bn}>"),
                &Type::Dict(Box::new(at.clone()), Box::new(bt.clone())),
            );
        }
    }
    // 6. tuple<a,b>
    for (an, at) in &base {
        for (bn, bt) in &base {
            row(
                &mut out,
                &format!("tuple<{an},{bn}>"),
                &Type::Tuple(vec![at.clone(), bt.clone()]),
            );
        }
    }
    // 7. callable<a,b>  (one param a, return b)
    for (an, at) in &base {
        for (bn, bt) in &base {
            row(
                &mut out,
                &format!("callable<{an},{bn}>"),
                &Type::Callable(vec![at.clone()], Box::new(bt.clone())),
            );
        }
    }
    // 8. list<list<a>>  (depth-2 recursion through the _inner path)
    for (an, at) in &base {
        row(
            &mut out,
            &format!("list<list<{an}>>"),
            &Type::List(Box::new(Type::List(Box::new(at.clone())))),
        );
    }
    // 9. array<dtype,ndim> — the M2 typed-array boundary (M2a-3b binding). dtypes
    //    in `ArrayDtype` declaration order; ndim ∈ {1, 2}. A 1-D array is eligible
    //    AND representable (`1 1`); a 2-D array is NOT eligible yet (M2b) but still
    //    representable (`0 1`) — the two arms that witness `is_wasm_eligible(ty) ⇒
    //    to_wasm_type(ty).is_some()` holds for arrays with and without admission.
    for dt in [
        pyths_types::types::ArrayDtype::Int32,
        pyths_types::types::ArrayDtype::Int64,
        pyths_types::types::ArrayDtype::Float32,
        pyths_types::types::ArrayDtype::Float64,
        pyths_types::types::ArrayDtype::Uint8,
    ] {
        for ndim in [1u32, 2] {
            row(
                &mut out,
                &format!("array<{},{ndim}>", dt.spelling()),
                &Type::Array(dt, ndim),
            );
        }
    }

    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn analyze(src: &str) -> Certificate {
        let module = pyths_parser::parse(src).expect("parse");
        build_certificate(&module)
    }

    #[test]
    fn admitted_numeric_function_certified() {
        let cert = analyze("def add(a: int, b: int) -> int:\n    return a + b\n");
        assert!(cert.admitted_names().contains(&"add"));
        let module =
            pyths_parser::parse("def add(a: int, b: int) -> int:\n    return a + b\n").unwrap();
        let out = crate::codegen_wasm(&module);
        assert!(check_certificate(&cert, &out.wasm, &module).is_empty());
    }

    #[test]
    fn optional_boundary_is_not_admitted() {
        // The regression the Lean soundness theorem generalizes: Optional has
        // no WASM lowering, so it must never be admitted.
        let cert = analyze(
            "def f(x: Optional[int]) -> int:\n    return 1\ndef g(a: int) -> int:\n    return a\n",
        );
        assert!(!cert.admitted_names().contains(&"f"));
        assert!(cert.admitted_names().contains(&"g"));
    }

    #[test]
    fn tampered_admission_is_rejected() {
        // Hand-forge a certificate that admits an Optional boundary type; the
        // checker must reject it on both the boundary rule AND lowering.
        let cert = Certificate {
            funcs: vec![AdmissionRecord {
                name: "bad".to_string(),
                params: vec![("x".to_string(), Type::Optional(Box::new(Type::Int)))],
                return_type: Type::Int,
                admitted: true,
                body_in_fragment: true,
            }],
        };
        // Non-empty but export-less fake module → also flags "absent from exports".
        let fake = b"\0asm\x01\x00\x00\x00".to_vec();
        // `bad` does not exist in this (empty) module, so re-derivation also
        // rejects it — but the boundary + lowering violations still fire.
        let empty = pyths_parser::parse("").unwrap();
        let v = check_certificate(&cert, &fake, &empty);
        assert!(
            v.iter().any(|m| m.contains("admission rule rejects")),
            "{v:?}"
        );
        assert!(v.iter().any(|m| m.contains("NO WASM lowering")), "{v:?}");
    }

    #[test]
    fn forged_body_rejected_admission_is_caught_by_rederivation() {
        // A function with an ELIGIBLE boundary (int -> int) whose BODY is not in
        // the WASM fragment (calls `print`, not a whitelisted numeric builtin).
        // The real analysis REJECTS it; a forged certificate that records it as
        // admitted must be caught by the admission re-derivation — this is the
        // gap D1/CRIT-20 flagged (body-in-fragment was previously trusted).
        let src = "def f(a: int) -> int:\n    print(a)\n    return a\n";
        let module = pyths_parser::parse(src).unwrap();
        // Sanity: the honest analysis does NOT admit `f`.
        let honest = build_certificate(&module);
        assert!(
            !honest.admitted_names().contains(&"f"),
            "expected `f` to be body-rejected"
        );
        // Forge a cert claiming `f` is admitted with an eligible boundary.
        let forged = Certificate {
            funcs: vec![AdmissionRecord {
                name: "f".to_string(),
                params: vec![("a".to_string(), Type::Int)],
                return_type: Type::Int,
                admitted: true,
                body_in_fragment: true,
            }],
        };
        let out = crate::codegen_wasm(&module);
        let v = check_certificate(&forged, &out.wasm, &module);
        assert!(
            v.iter()
                .any(|m| m.contains("re-derivation from the module does not admit it")),
            "re-derivation should reject the forged body-rejected admission: {v:?}"
        );
    }

    #[test]
    fn rejected_function_must_not_be_exported() {
        // A certificate claiming `g` was rejected, but the artifact exports it.
        let module = pyths_parser::parse("def g(a: int) -> int:\n    return a\n").unwrap();
        let out = crate::codegen_wasm(&module);
        let cert = Certificate {
            funcs: vec![AdmissionRecord {
                name: "g".to_string(),
                params: Vec::new(),
                return_type: Type::Void,
                admitted: false,
                body_in_fragment: false,
            }],
        };
        let v = check_certificate(&cert, &out.wasm, &module);
        assert!(
            v.iter()
                .any(|m| m.contains("present in the emitted WASM exports")),
            "{v:?}"
        );
    }

    #[test]
    fn export_parser_reads_names() {
        let module =
            pyths_parser::parse("def add(a: int, b: int) -> int:\n    return a + b\n").unwrap();
        let out = crate::codegen_wasm(&module);
        let names = parse_wasm_func_exports(&out.wasm).expect("parse exports");
        assert!(names.iter().any(|n| n == "add"), "exports: {names:?}");
    }

    #[test]
    fn admission_table_is_sound_on_every_row() {
        // Finite witness of `wasm_admission_sound`: no row admits (elig=1)
        // a type with no lowering (lower=0).
        for line in admission_table().lines() {
            let bits: Vec<&str> = line.rsplitn(2, "-> ").collect();
            let rhs = bits[0];
            let mut it = rhs.split_whitespace();
            let elig = it.next().unwrap();
            let lower = it.next().unwrap();
            assert!(
                !(elig == "1" && lower == "0"),
                "UNSOUND admission row (admitted but unlowerable): {line}"
            );
        }
    }

    // ---- M2a-3: array admission flipped ON for 1-D (soundness held) ----
    //
    // M2a-0 added `Type::Array` + `WasmType::{F32,PtrArray}` as pure foundation
    // (non-eligible). M2a-3 flipped admission ON for **1-D** arrays; **M2b**
    // flips it ON for **2-D** too (row-major indexing + shape marshalling
    // landed). ndim>2 stays refused (the parser never builds it). The soundness
    // invariant `is_wasm_eligible(ty) ⇒ to_wasm_type(ty).is_some()` holds for
    // all: 1-D/2-D are eligible AND representable; ndim>2 is not eligible but
    // still representable, so the invariant can never be violated.
    #[test]
    fn array_1d_2d_admitted_ndim3_refused_soundness_holds() {
        use pyths_types::types::ArrayDtype;
        for dt in [
            ArrayDtype::Int32,
            ArrayDtype::Int64,
            ArrayDtype::Float32,
            ArrayDtype::Float64,
            ArrayDtype::Uint8,
        ] {
            for ndim in [1u32, 2, 3] {
                let ty = Type::Array(dt, ndim);
                // 1-D and 2-D admitted; ndim>2 refused.
                assert_eq!(
                    is_wasm_eligible(&ty),
                    ndim <= 2,
                    "M2b admits 1-D and 2-D arrays and refuses ndim>2: {ty}"
                );
                // Representable regardless — soundness holds even for the
                // not-yet-admitted 2-D case.
                let lowered = to_wasm_type(&ty);
                assert!(
                    lowered.is_some(),
                    "array must lower to Some(PtrArray): {ty}"
                );
                assert_eq!(
                    lowered.unwrap(),
                    crate::types::WasmType::PtrArray { dtype: dt, ndim }
                );
                // The machine-checked invariant: elig ⇒ some.
                assert!(!is_wasm_eligible(&ty) || to_wasm_type(&ty).is_some());
            }
        }
    }
}
