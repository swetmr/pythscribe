#[cfg(test)]
mod assign_order_584_tests;
pub mod boundary;
pub mod brand_names;
pub mod build_facts;
pub mod builtins;
#[cfg(test)]
mod callarg1_tests;
mod captured_global_rename;
pub mod cert;
#[cfg(test)]
mod comp1_tests;
pub mod cpython_stdlib_names;
pub mod crm_deps;
pub mod css_properties;
pub mod decimal_refusal;
pub mod dts;
pub mod emit;
mod f1_float_return;
pub mod fast_entries;
pub mod fstring_certain;
pub mod inline_name_sink;
#[cfg(test)]
mod inline_sites_complete_tests;
#[cfg(test)]
mod j1_tests;
#[cfg(test)]
mod js_temp_controls;
pub mod js_temps;
pub mod linc;
// Generated (one entry per line of the table); rustfmt would rewrap it and break the generator's byte check.
#[rustfmt::skip]
pub mod linc_table;
#[cfg(test)]
mod binding_namespace_tests;
pub mod crm_reach;
#[cfg(test)]
mod jsc1_r3_frame_tests;
pub mod lowering_table;
#[cfg(test)]
mod match_capture_order_778_tests;
pub mod method_lowering;
pub mod method_table;
pub mod module_sink;
#[cfg(test)]
mod obj_key_controls;
pub mod obj_key_sink;
pub mod package_imports;
// #675 items 3/4: the extractor's name index and membership test (witness tests).
#[cfg(test)]
mod extract_index_675_tests;
pub mod react;
pub mod refused_forms;
pub mod reserved;
#[cfg(test)]
mod reserved_controls;
pub mod sourcemap;
pub mod test_faults;
#[cfg(test)]
mod truthkind_737_tests;
pub mod view_escape;

pub use emit::JsCodegen;
pub use emit::{take_emit_overflow, MAX_EMIT_DEPTH};
pub use emit::{DeclKind, FinishedJs, ModuleDecl};
// E7 sub-part 3 r2: the manifest-membership assertion behind the
// fast-path shadow gate — exported (hidden) for the injection proof test.
#[doc(hidden)]
pub use emit::assert_specially_lowered_manifest;
#[doc(hidden)]
pub use emit::inline_runtime_for_test;
// delta4: the checked manifest of every compiler-emittable runtime symbol —
// consumed by the cli_test.rs export-surface drift guard.
pub use emit::{is_emittable_runtime_symbol, EMITTABLE_RUNTIME_SYMBOLS};
// E7 sub-part 3: the checked manifest of every specially-lowered builtin —
// consumed by the generated shadow matrix in behavioral_differential.rs.
pub use emit::SPECIALLY_LOWERED_BUILTINS;
pub use sourcemap::SourceMapBuilder;

/// Result of compilation with optional source map.
pub struct CodegenOutput {
    pub js: String,
    pub source_map: Option<String>,
    /// #444: the module's dependency record (`emit::ModuleDecl`, final-js byte offsets), or why the emitter's
    /// record does not match its output.
    pub decls: Result<Vec<emit::ModuleDecl>, String>,
}

/// Compile an AST module to JavaScript source code (with import statement for runtime).
pub fn codegen(module: &pyths_syntax::ast::Module) -> String {
    let mut gen = JsCodegen::new();
    gen.emit_module(module);
    gen.finish()
}

/// Like [`codegen`] but with `pyths.toml [npm.imports]` overrides
/// applied. Map keys are Python-source module names (with dots for
/// sub-paths); values are the JS module specifier emitted verbatim.
pub fn codegen_with_npm_imports(
    module: &pyths_syntax::ast::Module,
    npm_imports: &std::collections::HashMap<String, String>,
) -> String {
    let mut gen = JsCodegen::new();
    gen.set_npm_imports(npm_imports.clone());
    gen.emit_module(module);
    gen.finish()
}

/// #858: who decides the module's `__name__`. CPython's rule: the module the interpreter was started on is
/// `"__main__"`, every other module has its import name. Whoever starts the module knows which one it is, so the
/// command that asks for the emission says it here.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub enum ModuleName {
    /// The caller starts exactly this module (`pyths run`, `pyths test`): the literal `"__main__"`.
    Program,
    /// The caller imports this module and nothing starts it (a bundle's inner modules): the literal name.
    Named(String),
    /// The output can be started or imported (`pyths compile`, a bundle's entry): the runtime asks the host
    /// (`__pyModName`). `name` is the module's own name; `file` the stem of the file the output is written to
    /// (`None`: not known, `--stdout`).
    Host { name: String, file: Option<String> },
    /// As `Host`, with the name taken from the module's URL (a caller of this crate that gives no name).
    #[default]
    Unnamed,
}

/// Builder-style options for [`codegen_with_options`]. Each field has a
/// sensible default so callers only specify what they want non-default.
#[derive(Default)]
pub struct CodegenOptions<'a> {
    pub npm_imports: Option<&'a std::collections::HashMap<String, String>>,
    pub react_refresh: bool,
    pub wasm_skip: Option<&'a [String]>,
    pub wasm_glue_filename: Option<&'a str>,
    /// #729: the glue's user exception rows (`WasmCodegenOutput::custom_exceptions`), raised as this module's classes.
    pub wasm_exc_classes: Option<&'a std::collections::BTreeMap<String, i32>>,
    /// When `true`, runtime-helper imports are emitted from
    /// `"pyths-runtime/core"` instead of `"pyths-runtime"`. Set this
    /// for `--target worker` (Cloudflare Workers / DOM-free numeric output)
    /// so the compiled JS has no React/DOM transitive deps. (B-030 follow-up D)
    pub worker_runtime: bool,
    /// #493b Mb1a (requirements §6 NEW-H, r8 S5): the ARRAY KERNELS the WASM admission REFUSED
    /// (`(name, reason)`), computed ONCE by the CLI (`WasmCodegenOutput::array_kernels` ∩
    /// `rejected_functions`) on a js+wasm / edge build. The JS backend emits each one's body as
    /// the LOUD refusal stub (`raise NotImplementedError(<fn>: <reason>)`), never the JS
    /// typed-array body (whose element semantics are not NumPy's). `None` / empty: no stub (the
    /// pure `--target js` build keeps the JS body and the CLI warns, NEW-H's scope).
    pub refused_array_kernels: Option<&'a [(String, String)]>,
    /// #858: who decides `__name__` (`None`: [`ModuleName::Unnamed`]).
    pub module_name: Option<&'a ModuleName>,
}

/// Compile a module with the full set of optional codegen features.
/// `wasm_skip` + `wasm_glue_filename` together opt into bridge mode
/// (those functions become re-exports of the WASM glue).
pub fn codegen_with_options(
    module: &pyths_syntax::ast::Module,
    options: &CodegenOptions,
) -> String {
    codegen_with_options_and_decls(module, options).js
}

/// [`codegen_with_options`] with the module's dependency record (#444): every ES module declaration the
/// emitter wrote, with its specifier literal's span in the returned js (`CodegenOutput::decls`).
pub fn codegen_with_options_and_decls(
    module: &pyths_syntax::ast::Module,
    options: &CodegenOptions,
) -> CodegenOutput {
    let mut gen = JsCodegen::new();
    if let Some(imports) = options.npm_imports {
        gen.set_npm_imports(imports.clone());
    }
    if options.react_refresh {
        gen.enable_react_refresh();
    }
    if options.worker_runtime {
        gen.set_runtime_pkg("pyths-runtime/core");
    }
    if let Some(skip) = options.wasm_skip {
        gen.set_wasm_skip(skip.iter().cloned().collect());
    }
    if let (Some(_), Some(exc)) = (options.wasm_glue_filename, options.wasm_exc_classes) {
        gen.set_wasm_exc(exc.keys().cloned().collect());
    }
    if let Some(r) = options.refused_array_kernels {
        gen.set_refused_array_kernels(r.iter().cloned().collect());
    }
    if let Some(n) = options.module_name {
        gen.set_module_name(n.clone());
    }
    gen.emit_module(module);
    if let (Some(_), Some(glue)) = (options.wasm_skip, options.wasm_glue_filename) {
        gen.emit_wasm_reexports(glue);
    }
    let f = gen.finish_layout();
    CodegenOutput {
        js: f.js,
        source_map: None,
        decls: f.decls,
    }
}

/// Like [`codegen_with_options`] but also returns the subscript-routing
/// certificate (credible compilation, §7.2) and any codegen diagnostics.
pub struct CertifiedOutput {
    pub js: String,
    pub certificate: cert::Certificate,
    pub errors: Vec<String>,
    /// #444: the module's dependency record (see [`CodegenOutput::decls`]).
    pub decls: Result<Vec<emit::ModuleDecl>, String>,
}

pub fn codegen_certified(
    module: &pyths_syntax::ast::Module,
    options: &CodegenOptions,
) -> CertifiedOutput {
    let mut gen = JsCodegen::new();
    if let Some(imports) = options.npm_imports {
        gen.set_npm_imports(imports.clone());
    }
    if options.react_refresh {
        gen.enable_react_refresh();
    }
    if options.worker_runtime {
        gen.set_runtime_pkg("pyths-runtime/core");
    }
    if let Some(skip) = options.wasm_skip {
        gen.set_wasm_skip(skip.iter().cloned().collect());
    }
    if let (Some(_), Some(exc)) = (options.wasm_glue_filename, options.wasm_exc_classes) {
        gen.set_wasm_exc(exc.keys().cloned().collect());
    }
    if let Some(r) = options.refused_array_kernels {
        gen.set_refused_array_kernels(r.iter().cloned().collect());
    }
    if let Some(n) = options.module_name {
        gen.set_module_name(n.clone());
    }
    gen.emit_module(module);
    if let (Some(_), Some(glue)) = (options.wasm_skip, options.wasm_glue_filename) {
        gen.emit_wasm_reexports(glue);
    }
    let mut certificate = gen.take_certificate();
    let mut errors = gen.take_errors();
    // `finish_certified` returns the final js plus the layout needed to map the
    // BODY-relative site offsets (recorded during codegen, before the prelude)
    // to FINAL-js offsets: `final = body_shift + o` for `o >= directive_len`.
    // Stamp them onto the drained certificate so `check_certificate` can run
    // its positional (route-swap) cross-check. (`take_certificate` already
    // moved the cert off `gen`, so `finish` cannot set these itself.)
    let _ = reserved::take_sink_errors(); // of an emission whose entry point returns no errors
    let f = gen.finish_layout();
    errors.extend(reserved::take_sink_errors());
    certificate.body_shift = f.body_shift;
    certificate.directive_len = f.directive_len;
    CertifiedOutput {
        js: f.js,
        certificate,
        errors,
        decls: f.decls,
    }
}

/// #730: the scope of one single-file emission -- the program's module-level names that the inline
/// runtime reads as JS globals or declares itself are escaped while it is open (`reserved`).
fn inline_emission(module: &pyths_syntax::ast::Module) -> reserved::InlineEmission {
    reserved::enter_inline_emission(&JsCodegen::module_level_names(module))
}

/// Compile an AST module to self-contained JavaScript (runtime helpers inlined).
pub fn codegen_inline(module: &pyths_syntax::ast::Module) -> String {
    codegen_inline_checked(module).js
}

/// The inline emission WITH its codegen diagnostics (A.11 batch 1): `pyths run` / `test` /
/// `bundle` gate on the errors of the very emission they ship, so a compile-time refusal
/// (an unsupported builtin, a rejected import, a v0.2.10 boundary class) fails in the COMPILE
/// phase instead of surfacing as a node throw after the program's output.
///
/// ONE emission per command (review r1 SF3): the map-carrying variants below return the same
/// `errors`, so `run --explain` / `bundle --sourcemap` gate on the emission they ship instead of
/// emitting twice.
pub struct InlineOutput {
    pub js: String,
    pub errors: Vec<String>,
    /// The serialized `.map` JSON when the emission was asked for one (`--explain`).
    pub source_map: Option<String>,
    /// #858: the output asks its host for `__name__` (it carries `__pyModName`). Read from the runtime import set
    /// that is written, not from the [`ModuleName`] the caller asked for: see [`starter_decides_name`].
    pub asks_host: bool,
}

/// #858 controls: a command that decides `__name__` itself asks the host all the same.
pub fn starter_asks_host_fault() -> bool {
    test_faults::is_active("js_modname_starter_asks_host")
        || test_faults::is_active("js_modname_starter_unchecked")
}

/// #858: the output of a command that itself decides `__name__` (`pyths run`, `pyths test`, a bundle's inner
/// module) never asks the host. The command calls this on what it is about to write, whatever it asked for.
pub fn starter_decides_name(command: &str, asks_host: bool) -> Result<(), String> {
    if asks_host && !test_faults::is_active("js_modname_starter_unchecked") {
        return Err(format!(
            "internal compiler error: the output of `{command}` asks the host for `__name__`"
        ));
    }
    Ok(())
}

pub fn codegen_inline_checked(module: &pyths_syntax::ast::Module) -> InlineOutput {
    codegen_inline_checked_as(module, &ModuleName::Unnamed)
}

/// [`codegen_inline_checked`] of a module whose `__name__` `name` decides.
pub fn codegen_inline_checked_as(
    module: &pyths_syntax::ast::Module,
    name: &ModuleName,
) -> InlineOutput {
    let _scope = inline_emission(module);
    let mut gen = JsCodegen::new_inline();
    gen.set_module_name(name.clone());
    gen.emit_module(module);
    let mut errors = gen.take_errors();
    let asks_host = gen.asks_host_name();
    let js = gen.finish();
    errors.extend(reserved::take_sink_errors());
    InlineOutput {
        js,
        errors,
        source_map: None,
        asks_host,
    }
}

/// Inline-runtime codegen with source maps — used by `pyths run --explain`.
/// Output is a self-contained `.mjs` (no external imports) plus a `.js.map`
/// JSON string for mapping post-mortem stack frames back to `.ps` source,
/// with the emission's codegen diagnostics (gate on `errors` before writing).
pub fn codegen_inline_with_sourcemap(
    module: &pyths_syntax::ast::Module,
    source: &str,
    source_file: &str,
    output_file: &str,
    name: &ModuleName,
) -> InlineOutput {
    let _scope = inline_emission(module);
    let mut gen = JsCodegen::new_inline();
    gen.set_module_name(name.clone());
    gen.enable_sourcemap(source, source_file, output_file);
    gen.emit_module(module);
    let mut errors = gen.take_errors();
    let asks_host = gen.asks_host_name();
    let (js, source_map) = gen.finish_with_sourcemap();
    errors.extend(reserved::take_sink_errors());
    InlineOutput {
        js,
        errors,
        source_map: Some(source_map),
        asks_host,
    }
}

/// Inline-runtime codegen returning the RAW resolved source mappings (final-JS
/// positions) instead of serialized JSON — used by `pyths bundle --sourcemap`
/// to compose per-module maps into one multi-source bundle map. Carries the
/// emission's codegen diagnostics (gate on `errors` before writing).
pub struct InlineRawMapOutput {
    pub js: String,
    pub mappings: Vec<sourcemap::Mapping>,
    pub errors: Vec<String>,
    /// As [`InlineOutput::asks_host`].
    pub asks_host: bool,
}

pub fn codegen_inline_with_raw_map(
    module: &pyths_syntax::ast::Module,
    source: &str,
    source_file: &str,
    name: &ModuleName,
) -> InlineRawMapOutput {
    let _scope = inline_emission(module);
    let mut gen = JsCodegen::new_inline();
    gen.set_module_name(name.clone());
    gen.enable_sourcemap(source, source_file, source_file);
    gen.emit_module(module);
    let mut errors = gen.take_errors();
    let asks_host = gen.asks_host_name();
    let (js, mappings) = gen.finish_with_raw_map();
    errors.extend(reserved::take_sink_errors());
    InlineRawMapOutput {
        js,
        mappings,
        errors,
        asks_host,
    }
}

/// Generate TypeScript declaration file (.d.ts) from an AST module.
pub fn codegen_dts(module: &pyths_syntax::ast::Module) -> String {
    let mut gen = dts::DtsGenerator::new();
    gen.generate(module)
}

/// Compile an AST module to JavaScript, skipping WASM-compiled functions and
/// re-exporting them from the glue module. `npm_imports` is consulted before
/// the built-in module-resolution chain (pass an empty `HashMap` for the
/// default behavior).
pub fn codegen_with_wasm_bridge(
    module: &pyths_syntax::ast::Module,
    wasm_functions: &[String],
    glue_filename: &str,
    npm_imports: &std::collections::HashMap<String, String>,
) -> String {
    let mut gen = JsCodegen::new();
    gen.set_npm_imports(npm_imports.clone());
    gen.set_wasm_skip(wasm_functions.iter().cloned().collect());
    gen.emit_module(module);
    gen.emit_wasm_reexports(glue_filename);
    gen.finish()
}

/// Compile an AST module to JavaScript with source map. `npm_imports` is
/// consulted before the built-in module-resolution chain (pass an empty
/// `HashMap` for the default behavior). When `worker_runtime` is `true`,
/// runtime-helper imports come from `"pyths-runtime/core"` (B-030 follow-up D).
pub fn codegen_with_sourcemap(
    module: &pyths_syntax::ast::Module,
    source: &str,
    source_file: &str,
    output_file: &str,
    npm_imports: &std::collections::HashMap<String, String>,
) -> CodegenOutput {
    codegen_with_sourcemap_and_options(
        module,
        source,
        source_file,
        output_file,
        npm_imports,
        false,
        false,
    )
}

/// Like [`codegen_with_sourcemap`] but with extended options.
/// - `worker_runtime`: import runtime helpers from `"pyths-runtime/core"`.
/// - `omit_sources_content` (A17): drop `sourcesContent` from the emitted map
///   so original `.ps` source is not shipped in production `.js.map` files.
pub fn codegen_with_sourcemap_and_options(
    module: &pyths_syntax::ast::Module,
    source: &str,
    source_file: &str,
    output_file: &str,
    npm_imports: &std::collections::HashMap<String, String>,
    worker_runtime: bool,
    omit_sources_content: bool,
) -> CodegenOutput {
    let opts = CodegenOptions {
        npm_imports: Some(npm_imports),
        worker_runtime,
        ..Default::default()
    };
    codegen_with_sourcemap_full(
        module,
        source,
        source_file,
        output_file,
        &opts,
        omit_sources_content,
    )
}

/// Sourcemap codegen with the FULL [`CodegenOptions`] set — closes the
/// `--sourcemap` + auto/kernel gap where the sourcemap path ignored
/// `wasm_skip`/`wasm_glue_filename` (and `react_refresh`), so a kernel
/// module's `--sourcemap` output did not route through the WASM glue while
/// the non-sourcemap output did. The bridge re-exports are appended after the
/// mapped body and carry no mappings (they are generated shim lines, not
/// user code), so `.ps` frame resolution is unaffected.
pub fn codegen_with_sourcemap_full(
    module: &pyths_syntax::ast::Module,
    source: &str,
    source_file: &str,
    output_file: &str,
    options: &CodegenOptions,
    omit_sources_content: bool,
) -> CodegenOutput {
    let mut gen = JsCodegen::new();
    if let Some(imports) = options.npm_imports {
        gen.set_npm_imports(imports.clone());
    }
    if options.react_refresh {
        gen.enable_react_refresh();
    }
    if options.worker_runtime {
        gen.set_runtime_pkg("pyths-runtime/core");
    }
    if let Some(skip) = options.wasm_skip {
        gen.set_wasm_skip(skip.iter().cloned().collect());
    }
    if let (Some(_), Some(exc)) = (options.wasm_glue_filename, options.wasm_exc_classes) {
        gen.set_wasm_exc(exc.keys().cloned().collect());
    }
    if let Some(r) = options.refused_array_kernels {
        gen.set_refused_array_kernels(r.iter().cloned().collect());
    }
    if let Some(n) = options.module_name {
        gen.set_module_name(n.clone());
    }
    gen.enable_sourcemap(source, source_file, output_file);
    gen.set_omit_sources_content(omit_sources_content);
    gen.emit_module(module);
    if let (Some(_), Some(glue)) = (options.wasm_skip, options.wasm_glue_filename) {
        gen.emit_wasm_reexports(glue);
    }
    let (js, source_map, decls) = gen.finish_with_sourcemap_and_decls();
    CodegenOutput {
        js,
        source_map: Some(source_map),
        decls,
    }
}
