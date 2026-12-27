pub mod abi;
pub mod bridge;
pub mod cert;
pub mod crm;
pub mod emit;
pub mod err_ledger;
pub mod numrepr_table;
// Spine M3: the K1 engine module (batch entry + the Optional tagged slot + the engine op table).
pub mod bindings;
pub mod engine;
pub mod engine_inclusion;
pub mod engine_ops;
pub mod opcells;
pub mod optable_dump;
pub mod optimize;
// The pending-error check on the emitted module (every user call is followed by the `__err_code` check).
pub mod pending_check;
mod status_globals;
// A.4 (spec 22-10-26-lib-a4-string-subset, R-A4-3): the sealed str-view tokens + `__strFinish`.
pub(crate) mod str_view;
// WASM production gate G1 (spec 29-09-26): region-evidence probes. TEST-ONLY, never shipped.
#[cfg(feature = "prod-exec")]
pub mod prod_exec;
#[cfg(feature = "test-faults")]
pub mod test_faults;
pub mod types;

// #493a M0 paired controls (the `cfg(test)` mutants; run by `cargo test --workspace`).
#[cfg(test)]
mod numrepr_controls;
// #493a M3 paired controls (the A3 division-family cells, the D5c(iii) gate).
#[cfg(test)]
mod numrepr_controls_m3;
// The paired controls of the emitted-module pending-error check.
#[cfg(test)]
mod pending_check_controls;
// #515 / #445 paired controls (the PLAN_445 root fix: raise-site dispatch + post-call check).
#[cfg(test)]
mod err_propagation_controls;
// G3 M1 paired controls (PLAN_wasm_gate_g3: C7 range trip count, C8 list-repeat bound, C9 alias scan).
#[cfg(test)]
mod g3_m1_controls;
#[cfg(test)]
mod glue_name_controls;
// #625: the heap allocator contract and the size guard, generated rows + paired mutants.
#[cfg(test)]
mod heap_alloc_controls;
// #493a A-M3b paired controls (THE scalar op table + the #534-independent guards).
#[cfg(test)]
mod numrepr_controls_m3b;
// #493b Mb1a paired controls (the NumPy element cells: the `np_cells.json` two-sided differential
// with NC33, the element SPOTs through wasmi, the OD5(a) channel-R rows).
#[cfg(test)]
mod numrepr_np_controls;
// A.4 A4-R paired controls (the str view representation, the scalar boundary, D-A8).
#[cfg(test)]
mod str_view_controls;
// A.4 A4-O paired controls (the structural ops, the binder, in-kernel lists, the reachability counters).
#[cfg(test)]
mod str_ops_controls;
// MU3 3.1 / 3.2 controls (V-U11, V-U12)
#[cfg(test)]
mod str_mu3_controls;
// K2NS paired controls (the engine-synthesised identifiers live outside the user namespace).
#[cfg(test)]
mod engine_name_controls;

use std::collections::{BTreeMap, BTreeSet};

use pyths_hir::{analyze_module, WasmAnalysis};
use pyths_syntax::ast::{Module, StmtKind};
use types::{to_wasm_type, WasmType};

/// #364 compile-time fallback reason recorded against a function that codegen
/// could not lower to VALID WASM (a type-lowering gap the AST-level fragment
/// checker did not catch — e.g. an i32 boolean stored into an i64 accumulator,
/// `ans += x < y`, cluster03). The function stays on the correct JS path.
const INVALID_WASM_FALLBACK_REASON: &str =
    "WASM codegen produced invalid WASM for this function (type-lowering gap); \
     it stays on the correct JS path (a compile-time fallback)";

/// Validate emitted WASM bytes against the spec (with the compiler's feature
/// set). `false` means the module would fail `WebAssembly.instantiate` — the
/// signal for the compile-time fallback.
fn wasm_is_valid(bytes: &[u8]) -> bool {
    if bytes.is_empty() {
        return true;
    }
    wasmparser::Validator::new().validate_all(bytes).is_ok()
}

/// Per-function metadata needed by the bridge generator.
pub struct WasmExportInfo {
    pub name: String,
    pub params: Vec<(String, WasmType)>,
    /// How many leading parameters are positional-only (`def f(a, /, b)`: 1): the glue's keyword binding never matches
    /// their names.
    pub pos_only: usize,
    /// None for void functions.
    pub return_type: Option<WasmType>,
    /// #493b Mb1a (requirements §2 "Channel O and array kernels", plan 1.0b): this export is an
    /// ARRAY KERNEL (its signature has an `Array[...]` param: the ONE authority
    /// `pyths_hir::wasm_analysis::is_array_kernel`). The glue never reroutes such an export to
    /// its JS twin for ANY reason (channel O, a repr mismatch, a trap, an arity miss): it takes
    /// the twinless dispositions (throw). Its marshalling is the same guarded (A4) boundary as
    /// every other export's.
    pub array_kernel: bool,
    /// The param indices the kernel may write (the `exports` row's `mutates`). The glue refuses a call
    /// in which an `Array` argument it writes shares storage with another `Array` argument.
    pub mutates: Vec<usize>,
}

/// Output from WASM code generation.
pub struct WasmCodegenOutput {
    /// The compiled WASM binary.
    pub wasm: Vec<u8>,
    /// Names of functions that were compiled to WASM.
    pub compiled_functions: Vec<String>,
    /// Functions that were rejected with reasons.
    pub rejected_functions: Vec<(String, String)>,
    /// #493b Mb1a: every top-level def the ONE authority `pyths_hir::wasm_analysis::is_array_kernel`
    /// classifies as an array kernel (admitted or not). The CLI intersects it with
    /// `rejected_functions` to emit the js+wasm loud refusal stubs and the NEW-H warning
    /// (requirements §6).
    pub array_kernels: Vec<String>,
    /// Per-function metadata for bridge generation.
    pub export_info: Vec<WasmExportInfo>,
    /// Sorted set of math.* functions imported (e.g. {"pow", "sqrt", "sin"}).
    /// Replaces the previous `needs_pow_import` boolean.
    pub math_imports: BTreeSet<String>,
    /// #534: the CORE-MATH routines the module calls through `pythscribe:crm.cr_<f>` placeholders,
    /// which `crm::finalize` replaces by the spliced routines (the `wasm` bytes above still carry the
    /// placeholders: run them through `crm::finalize` + `crm::verify_final` before any instantiation).
    /// `math_imports` is empty on every shipped module (the frozen arm that kept a host import is
    /// deleted, #493b Mb1a); only the NC39 `crm_host_import_fault` control populates it.
    pub crm_routines: BTreeSet<String>,
    /// Whether any compiled function uses strings, requiring string helpers in bridge.
    pub needs_strings: bool,
    /// Whether any compiled function uses raise/assert/try (Tier 7).
    /// When true, the bridge checks `__err_code` after every call and throws.
    pub needs_errors: bool,
    /// User-defined exception classes (name → error code), assigned codes 100+.
    /// Surfaced to the bridge so JS errors carry the correct `name`.
    pub custom_exceptions: BTreeMap<String, i32>,
    /// #585 round 5: the custom classes whose rows carry `"live": true` (the module text does not fix the
    /// class at a raise: `pyths_hir::exc_closed_rows`); the glue bakes them as the section rows carry them.
    pub exception_live: BTreeSet<String>,
    /// Whether any compiled function uses dict operations. When true, the
    /// bridge generates a `__dict` import namespace.
    pub needs_dicts: bool,
    /// #358: whether the module exports the `__ovf` i64-exactness flag
    /// (true for every non-empty module). The bridge checks the flag after
    /// every call and re-runs on the exact JS twin (or throws when no twin
    /// is available) instead of returning a silently wrapped value.
    pub has_ovf: bool,
    /// #562: the WASM-admission certificate of THIS compilation, built by the ONE
    /// constructor `cert::certificate_from_analysis` from the SETTLED analysis the
    /// `wasm` bytes were emitted from (after every typed-phase / #364 / settle-call
    /// demotion). `compiled_functions` and `certificate.admitted_names()` are the
    /// same set by construction.
    pub certificate: cert::Certificate,
    /// Spine 2.7a M-B (§1.6): the `exports` rows written into `wasm`'s `pyths.abi` section, one
    /// per compiled export in export order — `abi::rows_of` over the SAME settled analysis the
    /// bytes were emitted from (bridge, tests and `--emit-cert` read this one source). `[]` when
    /// no function is admitted.
    pub exports_rows: Vec<abi::ExportRow>,
    /// #585: the module's user exception classes as its `pyths.abi` section carries them (`exceptions`: code, name,
    /// CPython MRO names), the ONE table every host reads; empty for a module without one.
    pub exception_rows: Vec<abi::ExceptionRow>,
}

impl WasmCodegenOutput {
    /// Backwards-compatible accessor: was math.pow imported?
    pub fn needs_pow_import(&self) -> bool {
        self.math_imports.contains("pow") || self.crm_routines.contains("pow")
    }
}

/// Empty output (no function admitted to WASM). Carries the rejection reasons
/// through so `--verbose` can explain why each function stayed on the JS path,
/// and certifies the SETTLED analysis (#562: every function rejected).
fn empty_output(analysis: WasmAnalysis) -> WasmCodegenOutput {
    debug_assert!(analysis.eligible.is_empty());
    let certificate = cert::certificate_from_analysis(&analysis);
    // #493b Mb1a (NEW-H): the array-kernel set comes from the SETTLED analysis, never from the
    // emitted module -- a module whose every function is refused still names its array kernels,
    // so the CLI's refusal stub (rejected ∩ array kernels) covers the all-refused module too.
    let array_kernels = analysis.array_kernels.iter().cloned().collect();
    WasmCodegenOutput {
        wasm: vec![],
        compiled_functions: vec![],
        rejected_functions: analysis.rejected,
        array_kernels,
        export_info: vec![],
        math_imports: BTreeSet::new(),
        crm_routines: BTreeSet::new(),
        needs_strings: false,
        needs_errors: false,
        custom_exceptions: BTreeMap::new(),
        exception_live: BTreeSet::new(),
        needs_dicts: false,
        has_ovf: false,
        certificate,
        exports_rows: vec![],
        exception_rows: vec![],
    }
}

// #493a M3 (review B1): the `cfg(test)` mutant that skips the post-refusal caller-demotion
// fixpoint (the pre-fix drain: the refused function is dropped, its callers stay admitted).
#[cfg(test)]
thread_local! {
    pub(crate) static SETTLE_FIXPOINT_OFF: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}
#[cfg(test)]
fn settle_fixpoint_off() -> bool {
    SETTLE_FIXPOINT_OFF.with(|c| c.get())
}
#[cfg(not(test))]
#[inline]
fn settle_fixpoint_off() -> bool {
    false
}

/// #493a M3 (review B1, the ONE demotion authority of the codegen): move every
/// `(name, reason)` from `eligible` to `rejected`, THEN re-run the analysis's
/// caller-demotion fixpoint to a fixed point, so no admitted function calls a
/// refused one. Every codegen-side removal (the typed-admission drain and the #364
/// invalid-module fallback, trials included) goes through here; `emit_call`'s
/// `unreachable` backstop covers anything that still slips.
fn demote(
    module: &Module,
    analysis: &mut WasmAnalysis,
    removals: impl IntoIterator<Item = (String, String)>,
) {
    for (name, reason) in removals {
        if analysis.eligible.remove(&name).is_some() {
            analysis.rejected.push((name, reason));
        }
    }
    if !settle_fixpoint_off() {
        analysis.settle_call_consistency(module);
    }
}

/// A trial copy of `analysis` without `names` (settled like the real demotion, so the
/// trial emits exactly what that demotion would ship).
fn trial_without(module: &Module, analysis: &WasmAnalysis, names: &[&String]) -> WasmAnalysis {
    let mut reduced = WasmAnalysis {
        eligible: analysis.eligible.clone(),
        rejected: Vec::new(),
        shadow_bindings: analysis.shadow_bindings.clone(),
        array_kernels: analysis.array_kernels.clone(),
    };
    demote(
        module,
        &mut reduced,
        names.iter().map(|n| ((*n).clone(), String::new())),
    );
    reduced
}

/// #364 compile-time fallback: given that emitting `analysis.eligible` yields
/// INVALID WASM (would fail `WebAssembly.instantiate`), move the offending
/// function(s) from `eligible` to `rejected` until the remaining admitted set
/// emits valid WASM (possibly the empty set). Precisely isolates a single
/// culprit by leave-one-out (`ans += x < y` — cluster03); handles multiple
/// interacting culprits by removing candidates deterministically until valid.
/// Only ever runs when the initial emit is already invalid, so the happy path
/// pays one validation, not this loop.
fn exclude_invalid_functions(
    module: &Module,
    analysis: &mut WasmAnalysis,
    engine: Option<&engine::EnginePlan>,
) {
    loop {
        if analysis.eligible.is_empty() {
            return;
        }
        let mut names: Vec<String> = analysis.eligible.keys().cloned().collect();
        names.sort();

        // Try to isolate a single culprit: the function whose removal makes the
        // rest of the admitted set validate.
        let mut isolated = false;
        for n in &names {
            let reduced = trial_without(module, analysis, &[n]);
            let bytes =
                emit::WasmEmitter::with_engine(engine.cloned()).emit_module(module, &reduced);
            if reduced.eligible.is_empty() || wasm_is_valid(&bytes) {
                demote(
                    module,
                    analysis,
                    [(n.clone(), INVALID_WASM_FALLBACK_REASON.to_string())],
                );
                isolated = true;
                break;
            }
        }
        if isolated {
            return;
        }

        // No single removal validated → try PAIRS before demoting blindly
        // (opus r5/NEW-r5-3: `names[0]` was an innocent alphabetically-first
        // function while the two real culprits stayed). O(n²) emits, n small.
        for i in 0..names.len() {
            for j in (i + 1)..names.len() {
                let reduced = trial_without(module, analysis, &[&names[i], &names[j]]);
                let bytes =
                    emit::WasmEmitter::with_engine(engine.cloned()).emit_module(module, &reduced);
                if reduced.eligible.is_empty() || wasm_is_valid(&bytes) {
                    demote(
                        module,
                        analysis,
                        [&names[i], &names[j]]
                            .map(|n| (n.clone(), INVALID_WASM_FALLBACK_REASON.to_string())),
                    );
                    return;
                }
            }
        }
        // Still invalid → three or more interacting culprits. Remove the first
        // candidate and re-loop; each pass drops ≥1 function, so this
        // terminates (worst case: empty admitted set → no WASM, all JS).
        let n = names[0].clone();
        demote(
            module,
            analysis,
            [(n, INVALID_WASM_FALLBACK_REASON.to_string())],
        );
    }
}

/// Compile a PythScribe module to WASM, targeting only eligible numeric functions.
/// #493a A1 (M0 exit): the BASE-agreement report of the ONE typing engine over a module.
pub struct NumReprReport {
    /// Every `expr_type` call where `compute_type(repr_of(e))` differed from the BASE
    /// typer (function, form, both types, span). The M0 exit requires this EMPTY over
    /// every corpus (`crates/pyths_codegen_wasm/tests/numrepr_agreement.rs`).
    pub disagreements: Vec<String>,
    /// The `Mixed` census: every site where two distinct reprs meet and the BASE compute
    /// type is kept (the M1 refusal list; `evidence/m0-mixed-census.txt`).
    pub census: Vec<String>,
    /// The functions the module emitted (admitted by the analysis), for the coverage line.
    pub emitted: Vec<String>,
    /// The array-kernel set (`is_array_kernel`), for the evidence.
    pub array_kernels: Vec<String>,
    /// #493a M0 (review B1): locals pre-scan sites where the A1 answer differs from the live
    /// BASE answer — the M1 pre-scan census (recorded, never live at M0).
    pub prescan_census: Vec<String>,
}

/// Emit `module` once with the agreement check on and return what A1 recorded (every
/// function, array kernels included: #493b Mb1a).
pub fn numrepr_report(module: &Module) -> NumReprReport {
    let analysis = analyze_module(module);
    let mut e = emit::WasmEmitter::new();
    e.enable_numrepr_check();
    if !analysis.eligible.is_empty() {
        let _ = e.emit_module(module, &analysis);
    }
    let (disagreements, census) = e.numrepr_report();
    NumReprReport {
        disagreements,
        census,
        prescan_census: e.numrepr_prescan_census(),
        emitted: analysis.eligible.keys().cloned().collect(),
        array_kernels: analysis.array_kernels.iter().cloned().collect(),
    }
}

pub fn codegen_wasm(module: &Module) -> WasmCodegenOutput {
    codegen_wasm_from(module, admission(module))
}

/// The HIR admission of the shipped driver. A `test-faults` build passes the active admission
/// mutant DOWN (`test_faults::admission_faults`); a shipped build is exactly `analyze_module`.
#[cfg(feature = "test-faults")]
fn admission(module: &Module) -> WasmAnalysis {
    pyths_hir::analyze_module_with_faults(module, test_faults::admission_faults())
}
#[cfg(not(feature = "test-faults"))]
fn admission(module: &Module) -> WasmAnalysis {
    analyze_module(module)
}

/// The admission faults the engine's admission runs under (a test build's; none on a release build): the body's
/// text classification types the body under the same ones.
#[cfg(feature = "test-faults")]
pub(crate) fn engine_admission_faults() -> pyths_hir::AdmissionFaults {
    test_faults::admission_faults()
}
#[cfg(not(feature = "test-faults"))]
pub(crate) fn engine_admission_faults() -> pyths_hir::AdmissionFaults {
    pyths_hir::AdmissionFaults::default()
}

/// #493a A-M3b (plan 4.1b; validation V2.4): the `--emit-numrepr-trace` map of `module` — for
/// every ADMITTED function (the settled set `codegen_wasm` compiles), one `(function, span start,
/// span end, cell id)` row per scalar cell its lowering dispatched through `numrepr_table`, in
/// emission order. The emit runs over the SAME settled analysis the shipped bytes come from.
pub fn numrepr_trace(module: &Module) -> Vec<(String, usize, usize, String)> {
    let out = codegen_wasm(module);
    if out.compiled_functions.is_empty() {
        return Vec::new();
    }
    let mut analysis = analyze_module(module);
    analysis
        .eligible
        .retain(|n, _| out.compiled_functions.contains(n));
    let mut e = emit::WasmEmitter::new();
    let _ = e.emit_module(module, &analysis);
    e.numrepr_trace()
}

/// Spine M3: compile the ENGINE module of `spec.target` (see `engine.rs`). `helpers` is the parsed
/// `engine::helper_source()` (the caller owns the parser). The target is specialised to the observed
/// lanes (D-11, the Optional tagged slot), admitted by the SHIPPED analysis + typed checks + the engine
/// operation table, and lowered with the batch entry; a target the drain demotes is a refusal naming its
/// reason, never a silent fallback. The emitted module is validated under the engine feature allowlist
/// and the import rule (R-A3-1: no import at all).
pub fn codegen_engine(
    module: &Module,
    helpers: &Module,
    spec: &engine::EngineSpec,
) -> Result<WasmCodegenOutput, engine::EngineRefusal> {
    codegen_engine_with(module, helpers, spec, &crm::Options::default(), None)
}

/// [`codegen_engine`] with the driver's splice options (`pyths compile --engine` passes its own, so a test-faults
/// `--crm-mutant` reaches the engine driver as it reaches the scalar one). The returned `wasm` IS the published
/// module (`crm::publish`'s `FinalModule` bytes): the pre-splice bytes are not reachable from the result.
/// `bindings_source`: the unit's source text, whose binding inventory (#634, the `pyths.bindings` section) goes into
/// the module BEFORE the publish, beside the ownership marker (as in the scalar driver); `None` adds no section.
pub fn codegen_engine_with(
    module: &Module,
    helpers: &Module,
    spec: &engine::EngineSpec,
    splice: &crm::Options,
    bindings_source: Option<&str>,
) -> Result<WasmCodegenOutput, engine::EngineRefusal> {
    // e2build8: THE refusal authority of an engine kernel. A kernel with no str lane whose body builds text takes
    // the typed str admission (E2.2a). When that route refuses it, the refusal the user sees is re-derived here:
    //   * the kernel compiles once E2's own text-kernel rules are lifted (`E2RulesLifted`): an E2 rule is the only
    //     thing that refuses it, and that refusal stands;
    //   * otherwise it is not a text kernel E2 admits, and the verdict is the merge base's: the kernel is compiled
    //     on the numeric route (`BodyText::Never`), whose own walk names the first form it refuses.
    // So a kernel the merge base refuses keeps the merge base's refusal (text, key and precedence), whatever the two
    // admission walks would each have named first.
    let body_text = std::cell::Cell::new(false);
    // the observer of the probing compile (test-faults builds only): the whole compile with E2's rules lifted
    let _observer = engine_fault("engine_e2_rules_lifted").then(emit::E2RulesLifted::on);
    let published =
        |o: Option<WasmCodegenOutput>| o.expect("a publishing compile returns its module");
    let first = engine_compile(
        module,
        helpers,
        spec,
        Some((splice, bindings_source)),
        engine::BodyText::Decide,
        &body_text,
    )
    .map(published);
    match first {
        Err(refusal) if body_text.get() && !engine_fault("engine_refusal_rederivation_dropped") => {
            let e2_rule = engine_fault("engine_refusal_always_e2_rule") || {
                let _lifted = emit::E2RulesLifted::on();
                let unused = std::cell::Cell::new(false);
                engine_compile(
                    module,
                    helpers,
                    spec,
                    None,
                    engine::BodyText::Decide,
                    &unused,
                )
                .is_ok()
            };
            if e2_rule {
                Err(refusal)
            } else {
                let unused = std::cell::Cell::new(false);
                engine_compile(
                    module,
                    helpers,
                    spec,
                    Some((splice, bindings_source)),
                    engine::BodyText::Never,
                    &unused,
                )
                .map(published)
            }
        }
        r => r,
    }
}

/// One compile of the engine module on `route`. `splice` is the publish step's options and the bindings source; the
/// result is then always `Some(module)`. `None` is the probing compile of `codegen_engine_with` (only "it compiled"
/// is read, the module is discarded): it stops after emission, or, with E2's rules lifted, at the Unicode-database
/// refusal of a kernel the admission passed (`Ok(None)`: nothing but that E2 rule stands between the kernel and
/// emission, and an engine module cannot be emitted with the database unlinked -- the rule's own reason).
fn engine_compile(
    module: &Module,
    helpers: &Module,
    spec: &engine::EngineSpec,
    splice: Option<(&crm::Options, Option<&str>)>,
    route: engine::BodyText,
    body_text: &std::cell::Cell<bool>,
) -> Result<Option<WasmCodegenOutput>, engine::EngineRefusal> {
    let (m, plan) = engine::specialise_route(module, helpers, spec, route, body_text)?;
    // the engine admission mode: the engine-only calls pass the HIR whitelist, and the operation table decides
    let _engine_mode = pyths_hir::wasm_analysis::EngineModeGuard::on();
    let analysis = admission(&m);
    // E2.2 (plan 2.5 A-3): the Unicode database is not linked into an engine module (`crm::publish` splices only the
    // CRM and NUM consumers; E8 / MU3-E extends it). An admitted str kernel of the module -- the target AND every
    // explicit helper it carries, the set the emitter's UCD collection reads -- that needs a UCD entry is refused
    // before emission, whatever `UCD_ARMS_LIVE` says.
    if !engine_ucd_refusal_dropped() {
        if let Some(info) = analysis
            .eligible
            .values()
            .find(|i| i.str_kernel && !i.str_ucd.is_empty())
        {
            if emit::E2RulesLifted::active() {
                if splice.is_none() {
                    return Ok(None); // the probe: only this E2 rule refuses
                }
            } else {
                return Err(engine::EngineRefusal {
                reason: engine::R_NOT_COMPILABLE,
                message: format!(
                    "`{}` cannot be compiled to an engine kernel: `{}` reads the Unicode database ({}), and the \
                     Unicode database is not linked into an engine module",
                    plan.target,
                    info.name,
                    info.str_ucd
                        .iter()
                        .map(|e| e.to_string())
                        .collect::<Vec<_>>()
                        .join(", ")
                ),
            });
            }
        }
    }
    let mut out = codegen_wasm_from_with(&m, analysis, Some(&plan));
    if !out.compiled_functions.contains(&plan.target) {
        let why = out
            .rejected_functions
            .iter()
            .find(|(n, _)| *n == plan.target)
            .map(|(_, r)| r.clone())
            .unwrap_or_else(|| "it was not admitted to WASM".to_string());
        // e5rows2: a target demoted because a function of its unit was refused names that function's OWN reason
        // (followed along the call chain), so a helper's engine-table refusal keeps its key
        let why = callee_reasons(why, &out.rejected_functions);
        let reason = if why.contains(engine::OP_TAG) {
            engine::R_OP
        } else {
            engine::R_NOT_COMPILABLE
        };
        return Err(engine::EngineRefusal {
            reason,
            message: format!(
                "`{}` cannot be compiled to an engine kernel: {why}",
                plan.target
            ),
        });
    }
    let Some((splice, bindings_source)) = splice else {
        return Ok(Some(out));
    };
    // #634: the unit's binding inventory (read back by the runtime), in the merge base's place: before the
    // ownership marker when no correctly rounded routine is linked, after the linked module otherwise (below), so a
    // module the merge base compiles keeps the merge base's bytes
    let crm_linked = !out.crm_routines.is_empty();
    if let (Some(source), false) = (bindings_source, crm_linked) {
        bindings::append_section(&mut out.wasm, module, source);
    }
    // E2.1: EVERY engine module is published through the ONE authority `crm::publish` (the splice, then the publish
    // gate). Whether anything is linked (a CRM routine, the NUM codec) is decided by the module's own placeholder
    // imports inside the splice; a module with none keeps its bytes. The ownership marker goes in BEFORE the
    // publish, as in the scalar driver.
    optimize::append_generated_marker(&mut out.wasm);
    // a linked module carries its binding inventory after the linked bytes (the merge base's order): the section is
    // the publish's TRAILER, so the one publish gate runs on exactly the bytes that are written
    let mut trailer = Vec::new();
    if let (Some(source), true) = (bindings_source, crm_linked) {
        bindings::append_section(&mut trailer, module, source);
    }
    if !(engine_link_skipped() || engine_publish_keyed_on_crm() && out.crm_routines.is_empty()) {
        let fin = crm::publish_with_trailer(&out.wasm, crm::Blob::embedded(), splice, &trailer).map_err(|e| {
            engine::EngineRefusal {
                reason: engine::R_NOT_COMPILABLE,
                message: format!(
                    "`{}` cannot be compiled to an engine kernel: the publish gate refused the linked module \
                     (crm::publish: {e})",
                    plan.target
                ),
            }
        })?;
        out.wasm = fin.into_bytes();
    } else {
        // (the link / publish faults only: the unpublished bytes keep their section; the import rule below refuses them)
        out.wasm.extend_from_slice(&trailer);
    }
    engine::check_engine_module(&out.wasm)?;
    Ok(Some(out))
}

/// `why`, followed by the reason of each function it names as "calls `f`, which is not WASM-eligible", along the
/// chain (each function once): the demotion of a caller is the callee's refusal, whose reason is the one to report.
fn callee_reasons(mut why: String, rejected: &[(String, String)]) -> String {
    let mut seen: Vec<String> = Vec::new();
    let mut cur = why.clone();
    while let Some(f) = cur
        .split("calls `")
        .nth(1)
        .and_then(|r| r.split_once("`, which is not WASM-eligible"))
        .map(|(f, _)| f.to_string())
    {
        if seen.contains(&f) {
            break;
        }
        let Some((_, r)) = rejected.iter().find(|(n, _)| *n == f) else {
            break;
        };
        why = format!("{why}; `{f}`: {r}");
        cur = r.clone();
        seen.push(f);
    }
    why
}

/// The paired control of the engine link step: with it skipped the module keeps its placeholder import, which
/// the import rule refuses.
#[cfg(feature = "test-faults")]
fn engine_link_skipped() -> bool {
    test_faults::active().as_deref() == Some("engine_link_skipped")
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn engine_link_skipped() -> bool {
    false
}

/// Test-faults builds only: an engine mutant of this driver (paired controls).
#[cfg(feature = "test-faults")]
fn engine_fault(name: &str) -> bool {
    test_faults::active().as_deref() == Some(name)
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn engine_fault(_name: &str) -> bool {
    false
}

/// E2.2 control (i): the engine UCD refusal removed (run as the compound `ucd_arms_live+engine_ucd_refusal_dropped`,
/// so the arms are admitted and the compile reaches emission without the UCD placeholder).
#[cfg(feature = "test-faults")]
fn engine_ucd_refusal_dropped() -> bool {
    test_faults::active()
        .as_deref()
        .is_some_and(|a| a.split('+').any(|p| p == "engine_ucd_refusal_dropped"))
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn engine_ucd_refusal_dropped() -> bool {
    false
}

/// E2.1 control (b): the pre-E2 condition restored -- an engine module is published only when it calls a correctly
/// rounded routine, so a NUM-only module keeps its placeholder import and the import rule refuses it.
#[cfg(feature = "test-faults")]
fn engine_publish_keyed_on_crm() -> bool {
    test_faults::active().as_deref() == Some("engine_publish_keyed_on_crm")
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn engine_publish_keyed_on_crm() -> bool {
    false
}

/// #515 r4: the refusals of one emit that name a function OUTSIDE `eligible` (a `<lambda N>`
/// owner, a stale name). `demote` cannot act on such a name, so the function whose body holds the
/// refusal's `unreachable` would stay admitted and ship.
fn stray_refusals(typed: &[(String, String)], analysis: &WasmAnalysis) -> Vec<String> {
    typed
        .iter()
        .filter(|(n, _)| !analysis.eligible.contains_key(n))
        .map(|(n, _)| n.clone())
        .collect()
}

/// The shipped driver over a given analysis (`codegen_wasm` = this over `analyze_module`; the
/// controls drive it with an analysis whose HIR admission is bypassed).
#[doc(hidden)]
pub fn codegen_wasm_from(module: &Module, analysis: WasmAnalysis) -> WasmCodegenOutput {
    codegen_wasm_from_with(module, analysis, None)
}

/// Test builds only (`form-census`): append, for every compiled function, its admitted forms to the file named by
/// `WASM_FORM_CENSUS` (one JSON line each, tagged with `WASM_FORM_CENSUS_TAG` and the process id).
#[cfg(feature = "form-census")]
fn form_census_dump(compiled: &[String], engine: bool) {
    use std::io::Write;
    let Ok(path) = std::env::var("WASM_FORM_CENSUS") else {
        return;
    };
    let tag = std::env::var("WASM_FORM_CENSUS_TAG").unwrap_or_default();
    let mut text = String::new();
    for f in compiled {
        let forms = pyths_hir::wasm_analysis::forms::census::forms_of(f).unwrap_or_default();
        let forms: Vec<String> = forms.iter().map(|k| format!("{k:?}")).collect();
        text.push_str(&format!(
            "{{\"tag\": {tag:?}, \"pid\": {}, \"engine\": {engine}, \"function\": {f:?}, \"forms\": [{}]}}\n",
            std::process::id(),
            forms.join(", ")
        ));
    }
    if let Ok(mut fh) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
    {
        let _ = fh.write_all(text.as_bytes());
    }
}

/// How many leading parameters of the exported function `info` are positional-only: read from the `def` the analysis
/// admitted (a later `def` of a name replaces an earlier one). There is no other source for it, so a function without
/// its `def` stops the compiler: a guess would let the glue bind a positional-only parameter by keyword.
fn positional_only_count(module: &Module, info: &pyths_hir::wasm_analysis::WasmFuncInfo) -> usize {
    match module.body.get(info.stmt_index).map(|s| &s.kind) {
        Some(StmtKind::FuncDef { name, params, .. }) if *name == info.name => {
            params.iter().filter(|p| p.pos_only).count()
        }
        _ => panic!(
            "the exported function `{}` has no `def` in the module",
            info.name
        ),
    }
}

/// The shipped driver, optionally in ENGINE mode (spine M3): every emitter it builds carries the plan, so
/// the drain, the #364 validity fallback and the final emission all lower the same engine module.
fn codegen_wasm_from_with(
    module: &Module,
    mut analysis: WasmAnalysis,
    engine: Option<&engine::EnginePlan>,
) -> WasmCodegenOutput {
    if analysis.eligible.is_empty() {
        return empty_output(analysis);
    }

    // #364 compile-time fallback: emit once and validate. If the module is
    // invalid WASM (a lowering gap the AST fragment checker missed), demote the
    // offending function(s) to JS and settle on the largest admitted subset
    // that produces a valid module. Guarantees js+wasm output NEVER ships a
    // module that fails to instantiate. On the happy path this is a single
    // extra validation of an already-valid module.
    // v0.2.5 Cluster A: the TYPED admission pre-check runs inside the emitter
    // (it needs every local's type); functions it refuses move to `rejected`
    // WITH a reason and stay on the JS path. Removing a function can only
    // remove callers' targets (caught by the validity pass below), never
    // change another function's types, so one drain per emit converges.
    // #493a M3 (review B1): a removal DOES orphan its callers' call targets, and a void
    // `return g(...)` caller of a refused `g` is a VALID module (no validity catch), so
    // every drain round re-settles the caller-demotion fixpoint (`demote`, the ONE
    // codegen demotion authority) until no admitted function calls a refused one.
    loop {
        let (bytes, typed) =
            emit::WasmEmitter::emit_module_collecting_with(module, &analysis, engine.cloned());
        // #515 r4 (the drain invariant): every refusal names an eligible function. A stray one
        // means an emitted body holds an `unreachable` that no demotion removes: FAIL CLOSED
        // (every function takes the CPython/JS path) rather than ship it.
        let stray = stray_refusals(&typed, &analysis);
        if !stray.is_empty() {
            let reason = format!(
                "internal: an emit-time refusal was recorded against `{}`, which is not an admitted function; the module fails closed to the CPython/JS path",
                stray[0]
            );
            let all: Vec<(String, String)> = analysis
                .eligible
                .keys()
                .map(|n| (n.clone(), reason.clone()))
                .collect();
            demote(module, &mut analysis, all);
            return empty_output(analysis);
        }
        let before = analysis.eligible.len();
        if !typed.is_empty() {
            demote(module, &mut analysis, typed);
        }
        if analysis.eligible.is_empty() {
            return empty_output(analysis);
        }
        if analysis.eligible.len() < before {
            continue; // re-emit the smaller set (its typed phase may refuse more)
        }
        // Stable under the typed phase (no rejection removed an admitted function). If the
        // module is invalid, the #364 fallback demotes (through `demote`, fixpoint included)
        // and the typed phase re-runs on the reduced set (a backstop refusal can surface).
        if wasm_is_valid(&bytes) {
            break;
        }
        exclude_invalid_functions(module, &mut analysis, engine);
        if analysis.eligible.is_empty() {
            return empty_output(analysis);
        }
    }
    if analysis.eligible.is_empty() {
        return empty_output(analysis);
    }

    let mut emitter = emit::WasmEmitter::with_engine(engine.cloned());
    let wasm = emitter.emit_module(module, &analysis);
    let compiled_functions: Vec<String> = analysis.eligible.keys().cloned().collect();
    #[cfg(feature = "form-census")]
    form_census_dump(&compiled_functions, engine.is_some());
    // #562: certify the SETTLED admitted set — the analysis these bytes came from.
    let certificate = cert::certificate_from_analysis(&analysis);
    let exports_rows = match engine {
        Some(plan) => abi::engine_rows(module, &analysis, plan),
        None => abi::rows_of(module, &analysis),
    };

    // Build export_info from eligible functions
    let mut export_info: Vec<WasmExportInfo> = analysis
        .eligible
        .values()
        .map(|info| {
            let params: Vec<(String, WasmType)> = info
                .params
                .iter()
                .filter_map(|(name, ty)| to_wasm_type(ty).map(|wt| (name.clone(), wt)))
                .collect();
            let return_type = to_wasm_type(&info.return_type);
            let row = exports_rows.iter().find(|r| r.name == info.name);
            WasmExportInfo {
                // a param the row does not cover (none expected) counts as written: refusal, never silence
                mutates: match row {
                    Some(r) if params.len() == info.params.len() => r.mutates.clone(),
                    _ => (0..params.len()).collect(),
                },
                array_kernel: analysis.array_kernels.contains(&info.name),
                pos_only: positional_only_count(module, info),
                name: info.name.clone(),
                params,
                return_type,
            }
        })
        .collect();
    // Sort for deterministic output
    export_info.sort_by(|a, b| a.name.cmp(&b.name));

    // Math imports were collected during emit_module
    let math_imports = emitter.math_imports().clone();
    let crm_routines = emitter.crm_imports().clone();
    let needs_errors = emitter.needs_errors();
    let custom_exceptions = emitter.custom_exceptions().clone();
    let exception_live = emitter.exception_live().clone();
    let exception_rows = emitter.exception_rows();
    let needs_dicts = emitter.needs_dicts();

    // "Needs strings" really means "the module emitted a heap" — true for
    // string OR collection params/returns/bodies. Use the emitter's own flag
    // (the single source of truth) rather than recomputing a narrower version:
    // the codegen exports `__alloc`/`__heap_ptr` exactly when this is set, and
    // the bridge must agree so it emits the arena reset + marshallers (B-034).
    let needs_strings = emitter.needs_strings();

    WasmCodegenOutput {
        wasm,
        compiled_functions,
        rejected_functions: analysis.rejected,
        array_kernels: analysis.array_kernels.iter().cloned().collect(),
        export_info,
        math_imports,
        crm_routines,
        needs_strings,
        needs_errors,
        custom_exceptions,
        exception_live,
        needs_dicts,
        has_ovf: true,
        certificate,
        exports_rows,
        exception_rows,
    }
}

/// #491 (fable B1 — the twin-consistency invariant): the module whose JS
/// compilation is the glue's exact fallback twin (`__jsfb.<fn>`) of the
/// WASM-compiled functions. It is the ORIGINAL module's top-level `import` /
/// `from … import` statements plus the `compiled` `def`s, in source order — so a
/// twin body's free callee resolves under the SAME module binder set the WASM body
/// was admitted with: a builtin name with no binder → the builtin; a user def → the
/// user def (the twin module's own binding cell); a math import → the import.
/// Admission (SHADOW_BINDING_DESIGN.md §3) guarantees no other binder kind reaches
/// a WASM body. The ONE constructor for the twin — `pyths compile` and the tests
/// both use it (the CLI previously built a defs-only module inline, which dropped
/// every import: a `floor` twin was a ReferenceError at fallback time).
pub fn twin_module(module: &Module, compiled: &[String]) -> Module {
    use pyths_syntax::ast::StmtKind;
    let body = module
        .body
        .iter()
        .filter(|s| match &s.kind {
            StmtKind::Import { .. } | StmtKind::ImportFrom { .. } => true,
            StmtKind::FuncDef { name, .. } => compiled.contains(name),
            _ => false,
        })
        .cloned()
        .collect();
    Module {
        body,
        span: module.span,
    }
}

/// Generate JavaScript bridge/glue code for a WASM output (Browser default).
///
/// `js_twins` (#358): optional JS source containing the exact
/// (arbitrary-precision) implementations of the compiled functions —
/// embedded in the glue so a flagged `__ovf` call transparently re-runs on
/// the exact path. When `None`, a flagged call throws instead.
pub fn generate_bridge_js(
    output: &WasmCodegenOutput,
    wasm_filename: &str,
    js_twins: Option<&str>,
) -> String {
    bridge::generate_bridge(
        wasm_filename,
        &output.export_info,
        &output.math_imports,
        output.needs_strings,
        output.needs_errors,
        &output.custom_exceptions,
        &output.exception_live,
        output.needs_dicts,
        output.has_ovf,
        js_twins,
    )
}

/// #534: the js+wasm glue whose imports object binds exactly `math_imports` -- the FINAL module's
/// (`FinalModule::math_imports`; empty on every shipped module), never codegen's set.
pub fn generate_bridge_js_with(
    output: &WasmCodegenOutput,
    math_imports: &BTreeSet<String>,
    wasm_filename: &str,
    js_twins: Option<&str>,
) -> String {
    generate_bridge_js_with_sites(output, math_imports, wasm_filename, js_twins)
        .unwrap_or_else(|e| panic!("{e}"))
        .0
}

/// [`generate_bridge_js_with`] with the loader sites a bundler adjusts (`bridge::GlueSites`, #444), in byte
/// offsets of the returned glue.
pub fn generate_bridge_js_with_sites(
    output: &WasmCodegenOutput,
    math_imports: &BTreeSet<String>,
    wasm_filename: &str,
    js_twins: Option<&str>,
) -> Result<(String, bridge::GlueSites), String> {
    let (glue, sites) = bridge::generate_bridge_for_target_with_sites(
        bridge::BridgeTarget::Browser,
        wasm_filename,
        &[],
        &output.export_info,
        math_imports,
        output.needs_strings,
        output.needs_errors,
        &output.custom_exceptions,
        &output.exception_live,
        output.needs_dicts,
        output.has_ovf,
        js_twins,
    )?;
    Ok((glue, sites.expect("the browser loader reports its sites")))
}

/// #534 (requirements §4.2, the byte authority): the edge / server bridge built from the VERIFIED final
/// module -- the Workers base64 embed and every loader's imports object read the `FinalModule`, so an
/// embed of unverified (placeholder) bytes does not type-check.
pub fn generate_bridge_for_target_final(
    target: bridge::BridgeTarget,
    wasm_filename: &str,
    output: &WasmCodegenOutput,
    fin: &crm::FinalModule,
) -> Result<String, String> {
    bridge::generate_bridge_for_target_with_sites(
        target,
        wasm_filename,
        fin.bytes(),
        &output.export_info,
        &fin.math_imports(),
        output.needs_strings,
        output.needs_errors,
        &output.custom_exceptions,
        &output.exception_live,
        output.needs_dicts,
        output.has_ovf,
        None,
    )
    .map(|(glue, _)| glue)
}

/// Generate the bridge for a specific runtime target.
pub fn generate_bridge_for_target(
    target: bridge::BridgeTarget,
    wasm_filename: &str,
    output: &WasmCodegenOutput,
) -> String {
    bridge::generate_bridge_for_target(
        target,
        wasm_filename,
        &output.wasm,
        &output.export_info,
        &output.math_imports,
        output.needs_strings,
        output.needs_errors,
        &output.custom_exceptions,
        &output.exception_live,
        output.needs_dicts,
        output.has_ovf,
        // Edge targets are self-contained modules with no runtime import
        // resolution — no JS twin; a flagged call throws loudly instead of
        // returning a silently wrong value.
        None,
    )
}
