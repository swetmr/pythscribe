use clap::{Parser, Subcommand, ValueEnum};

mod commands;
mod sha256;

use commands::output::Verbosity;

/// How aggressively to run the `.psc` expander. Mirrors
/// [`pyths_config::ExpandMode`] so clap can derive a ValueEnum.
#[derive(Copy, Clone, Debug, PartialEq, Eq, ValueEnum)]
enum ExpandModeArg {
    /// Default: expand `.psc` files; pass `.ps` files through untouched.
    Auto,
    /// Expand every input regardless of extension.
    Always,
    /// Never expand, even for `.psc`. Useful for debugging.
    Never,
}

impl From<ExpandModeArg> for pyths_config::ExpandMode {
    fn from(value: ExpandModeArg) -> Self {
        match value {
            ExpandModeArg::Auto => pyths_config::ExpandMode::Auto,
            ExpandModeArg::Always => pyths_config::ExpandMode::Always,
            ExpandModeArg::Never => pyths_config::ExpandMode::Never,
        }
    }
}

#[derive(Parser)]
#[command(name = "pyths")]
#[command(about = "PythScribe — Write Python. Ship to the Web.")]
#[command(version)]
struct Cli {
    #[command(subcommand)]
    command: Commands,

    /// Suppress non-error output
    #[arg(long, global = true)]
    quiet: bool,

    /// Show verbose output (timings, debug info)
    #[arg(long, global = true)]
    verbose: bool,

    /// TEST BUILDS ONLY (`--features test-faults`): patch one step of the emitted settleCall body
    /// (spec 23-09-26 V-EH-M mutation controls). A release `pyths` has no such flag.
    #[cfg(feature = "test-faults")]
    #[arg(long, global = true)]
    test_fault: Option<String>,
}

#[derive(Subcommand)]
enum Commands {
    /// Compile a .ps or .psc file to JavaScript
    Compile {
        /// Input file path (.ps or .psc)
        file: String,

        /// Output file path (default: same name with .js extension)
        #[arg(short, long)]
        output: Option<String>,

        /// Print compiled JS to stdout instead of writing to file
        #[arg(long)]
        stdout: bool,

        /// Emit source map
        #[arg(long)]
        sourcemap: bool,

        /// Omit `sourcesContent` from the emitted `.js.map`. The map
        /// still resolves generated positions to `.ps` line:col, but the
        /// original source text (comments, server-side logic, secrets) is
        /// NOT inlined — recommended for production/edge builds where the
        /// `.map` may ship. Only meaningful with `--sourcemap`.
        #[arg(long)]
        no_sources_content: bool,

        /// Print per-phase timing breakdown
        #[arg(long)]
        timings: bool,

        /// Emit TypeScript declaration file (.d.ts). Declarations are now
        /// emitted BY DEFAULT for file builds, so this flag is a redundant
        /// explicit-on (kept so existing scripts don't break); use --no-dts
        /// to suppress.
        #[arg(long)]
        dts: bool,

        /// Suppress the default TypeScript declaration (.d.ts) emission.
        /// Declarations are emitted by default whenever a `.js` module file
        /// is written (never for --stdout).
        #[arg(long)]
        no_dts: bool,

        /// Compilation target. When omitted, the compiler routes
        /// automatically: numeric-kernel functions go to WASM with
        /// transparent glue, everything else stays JavaScript
        /// (`js+wasm` semantics — zero config). Pass an explicit target to
        /// pin placement instead. One of:
        ///   js        — JavaScript only
        ///   worker    — JS with runtime imports from pyths-runtime/core
        ///               (DOM-free, Cloudflare Worker / edge-safe)
        ///   wasm      — WASM only
        ///   js+wasm   — JS + WASM with browser glue
        ///   wasm-edge — Cloudflare Workers (base64-embedded WASM)
        ///   wasi      — WASI (Node.js node:wasi)
        ///   deno      — Deno (Deno.readFile loader)
        #[arg(long)]
        target: Option<String>,

        /// Watch the source file and recompile on change. Combines well with
        /// the incremental cache: subsequent compiles after no-op edits are
        /// near-instant.
        #[arg(long)]
        watch: bool,

        /// Control `.psc` compressed-source expansion.
        /// `auto` (default): expand `.psc`, pass `.ps` through.
        /// `always`: expand every file regardless of extension.
        /// `never`: never expand, even `.psc` files.
        #[arg(long, value_enum)]
        expand: Option<ExpandModeArg>,

        /// Emit + self-check a subscript-routing certificate (credible
        /// compilation): writes `<output>.cert.json` and validates the
        /// recorded routing decisions against the rules and the emitted
        /// JS. Non-zero exit on any violation. (JS target only.)
        #[arg(long)]
        emit_cert: bool,

        /// Emit React Refresh `$RefreshSig$` / `$RefreshReg$` boilerplate
        /// for `@component` functions. Intended for dev-mode builds run
        /// behind a build plugin (Vite, Next.js) that installs the
        /// matching runtime globals. Off by default.
        #[arg(long)]
        react_refresh: bool,

        /// Overwrite a pre-existing output file even if it does not look
        /// PythScribe-generated (lacks the generated marker). By default the
        /// compiler refuses to clobber a hand-written sibling (e.g. a
        /// hand-written `Counter.js` next to `Counter.ps`). Symlinked outputs
        /// are refused regardless of this flag.
        #[arg(long)]
        force: bool,
        /// Print, for every WASM-admitted function, the AST-node -> numeric-table cell-id
        /// map of its lowering (JSON `{"cells": [{function, start, end, line, col, cell}]}`) and
        /// exit without compiling.
        #[arg(long)]
        emit_numrepr_trace: bool,
        /// Write the module's dependency record `<output>.deps.json` beside the `.js`: every ES module
        /// declaration the compiler emitted (kind, specifier, the exact string literal and its span in the
        /// written `.js`, in UTF-16 code units) and, when the module has WASM sidecars, the glue's loader
        /// sites a bundler adjusts. The Vite / Next plugins read it instead of the JavaScript text.
        /// Not with `--stdout` / `--watch`; JS-module targets only.
        #[arg(long)]
        emit_deps: bool,
        /// Hidden (the pip `build_kernel` driver): emit the module with its CORE-MATH
        /// placeholder imports and do NOT splice (`pyths splice` runs after the pip optimizer).
        #[arg(long, hide = true)]
        emit_placeholders: bool,
        /// TEST-ONLY splicer / driver mutant (a test-faults build only).
        #[cfg(feature = "test-faults")]
        #[arg(long, hide = true)]
        crm_mutant: Option<String>,
        /// Compile the ENGINE module of one K1 (column) kernel instead of the module's exports:
        /// `--engine "<function>:<lane>[;<lane>...]"` (the column lane first, then one plain lane per
        /// batch constant; a lane is `int` / `float` / `bool`, optionally `| None` or `| NA`). Writes
        /// `<out>.wasm` exporting `__pyths_batch_<function>` (and the function itself when every lane is
        /// plain). Requires `--target wasm`. A refusal prints `error: engine refusal [<reason>]: ...`.
        #[arg(long)]
        engine: Option<String>,
        /// Print the K2 PROJECTION of one row kernel -- the constant-key fields its first
        /// parameter (the row) is read with, in first-occurrence order, and its constant count -- as one
        /// JSON line `{"fields":[...],"consts":N,"attrs":[...]}` on stdout (`attrs`: the fields read as
        /// `row.<name>`, which the runtime decides against the installed pandas), and exit without compiling (the runtime's
        /// ONE source of the columns a `DataFrame.apply(axis=1, engine=wasm)` reads). A refusal prints
        /// `error: engine refusal [<reason>]: ...`. Requires `--target wasm`.
        #[arg(long, value_name = "FUNCTION")]
        engine_project: Option<String>,

        /// Print the `pyths.bindings` payload of the file (the names its function / lambda /
        /// comprehension / class blocks read as globals, its `math.<attr>` reads, and the exact source
        /// text) on stdout, and exit without compiling: the runtime's binding inventory, the same
        /// payload every emitted `.wasm` carries. Requires `--target wasm`.
        #[arg(long)]
        engine_bindings: bool,

        /// With `--engine`, also write the unit's `pyths.bindings` payload (the inventory the module records)
        /// to PATH, before lowering, so a refused compile answers it too.
        #[arg(long, value_name = "PATH")]
        engine_bindings_out: Option<String>,

        /// The build fact `subclass-possible(B)` from the caller's build (`none`,
        /// `all`, or a comma list of bases such as `list,str`; the Vite / Next plugins pass the
        /// result of `pyths prescan`). Unioned with the project pre-scan and the file's own.
        #[arg(long, value_name = "SPEC")]
        build_facts: Option<String>,
    },

    /// Expand a .psc file into canonical .ps without compiling
    Expand {
        /// Input file path (.psc or .ps)
        file: String,

        /// Output file path (default: stdout)
        #[arg(short, long)]
        output: Option<String>,

        /// Verify the round-trip Iron Rule: canonicalize(expand(file)) must equal
        /// canonicalize(the sibling .ps). Exits non-zero on mismatch.
        #[arg(long)]
        verify: bool,
    },

    /// Type-check a .ps file without compiling
    Check {
        /// Input file path (.ps)
        file: String,

        /// Stop after the parser; skip the type checker. Exposes the
        /// authoritative parser's verdict in isolation (used by
        /// scripts/grammar-fuzz.py to compare against grammar/pyths.lark,
        /// which is a purely syntactic acceptor).
        #[arg(long)]
        syntax_only: bool,
    },

    /// Compile and run a .ps file using Node.js
    Run {
        /// Input file path (.ps)
        file: String,

        /// When the program crashes, print a Python-style explanation
        /// paragraph above the trace and map locations back to `.ps`
        /// source via source maps. Adds a small startup cost; useful
        /// for debugging.
        #[arg(long)]
        explain: bool,

        /// The build fact `subclass-possible(B)` (see `compile --build-facts`).
        #[arg(long, value_name = "SPEC")]
        build_facts: Option<String>,
    },

    /// Initialize a new PythScribe project
    Init {
        /// Project name
        name: Option<String>,
    },

    /// Run PythScribe test files
    Test {
        /// Path to test file or directory (default: current directory)
        path: Option<String>,

        /// Show verbose output
        #[arg(short, long)]
        verbose: bool,
    },

    /// Format PythScribe source files
    Fmt {
        /// Path to file or directory (default: current directory)
        path: Option<String>,

        /// Check formatting without writing changes
        #[arg(long)]
        check: bool,

        /// Indentation size in spaces (default: 4)
        #[arg(long, default_value = "4")]
        indent: usize,
    },

    /// Lint PythScribe files for common issues
    Lint {
        /// Path to file or directory (default: current directory)
        path: Option<String>,
    },

    /// Bundle a PythScribe project into a single JS file
    ///
    /// A bundle carries no standard-library module: a program whose modules import one (`math`, `json`, ...)
    /// is refused with `BUNDLE:M:<module>` and no file is written; use `pyths run` or `pyths compile` for it.
    Bundle {
        /// Entry file path (.ps)
        entry: String,

        /// Output file path (default: <entry>.bundle.js)
        #[arg(short, long)]
        output: Option<String>,

        /// Minify the output
        #[arg(long)]
        minify: bool,

        /// Emit a `<bundle>.js.map` alongside the bundle: user code maps to
        /// its `.ps` sources; the runtime/glue sections are ignore-listed
        /// (`ignoreList` + `x_google_ignoreList`) so DevTools step-into stays
        /// in `.ps` code. Not combinable with --minify.
        #[arg(long)]
        sourcemap: bool,

        /// Omit `sourcesContent` from the emitted bundle `.js.map` (as `compile
        /// --no-sources-content` does): the map still resolves generated positions to their
        /// `.ps` sources, but the original source text is not inlined —
        /// recommended for production/edge bundles where the `.map` may ship.
        /// Only meaningful with `--sourcemap`.
        #[arg(long)]
        no_sources_content: bool,
    },

    /// Manage the incremental-compilation cache.
    Cache {
        #[command(subcommand)]
        action: CacheAction,
    },

    /// Hidden: the CORE-MATH splice step and publish gate (`crm::finalize` + `crm::verify_final`),
    /// the same two functions `pyths compile` runs in-process after its own `wasm-opt`.
    #[command(hide = true)]
    Splice {
        /// The module to splice (or, with --check, to verify).
        input: Option<String>,
        /// Output path (default: rewrite the input in place).
        #[arg(short, long)]
        output: Option<String>,
        /// Run only the publish gate `verify_final` on INPUT (exit 1 naming every problem).
        #[arg(long)]
        check: bool,
        /// Print the embedded blob digest (the JIT-cache / prebuilt-freshness key) and exit.
        #[arg(long)]
        blob_digest: bool,
        /// TEST-ONLY: export the raw entries `__crm_<f>` of these routines (comma-separated; `all`).
        #[arg(long)]
        crm_export_raw: Option<String>,
        /// TEST-ONLY: export the uncanonicalized cores `cr_<f>`.
        #[arg(long)]
        crm_export_core: bool,
        /// TEST-ONLY: splice from a blob directory instead of the embedded blob (a poisoned-blob control).
        #[arg(long)]
        crm_blob: Option<String>,
        /// TEST-ONLY splicer mutant (a test-faults build only).
        #[cfg(feature = "test-faults")]
        #[arg(long)]
        crm_mutant: Option<String>,
    },

    /// (hidden): print what the compiler implements (the candidate source of the inclusion table) as
    /// JSON; CPython's `dir(builtins)` is read from stdin, one name per line (`scripts/gen_linc.py`).
    #[command(hide = true, name = "linc-candidates")]
    LincCandidates,

    /// Hidden: write the GENERATED JS runtime routine modules `<out>/<f>.js` (the standalone CR
    /// WASM modules, base64-embedded) from the embedded blob; `--check` byte-compares and re-gates them.
    #[command(hide = true, name = "crm-runtime")]
    CrmRuntime {
        /// The directory (`runtime/src/crm`).
        #[arg(long)]
        out: String,
        /// Regenerate in memory and compare (exit 1 naming every stale, edited or extra file).
        #[arg(long)]
        check: bool,
    },

    /// Print the third-party licence notices this binary embeds (the linked crates and the
    /// CORE-MATH / musl sources of the correctly rounded math routines), byte-for-byte.
    Licenses,

    /// Print this binary's build stamp as one canonical JSON line (evidence subject identity,
    /// spec 25-09-26). Hidden: a machine interface for the evidence writer, not a user command.
    #[command(hide = true, name = "build-info")]
    BuildInfo,

    /// The WASM production gate's operator-admission table, printed
    /// (`opcells::op_cell` over every operator × operand class) as JSON lines. Hidden: the
    /// derivation authority the domain generator reads, not a user command.
    #[command(hide = true, name = "op-table")]
    OpTable,
    /// Hidden: print THE scalar numeric-repr op table (`numrepr_table`): `json`
    /// (one object per cell), `text` (`verification/numrepr-table.txt`), `loud-rows`
    /// (`tests/pythscribe/loud_rows.json`) or `loud-eval` (stdin rows -> the Rust `loud_pred`
    /// kinds holding per row: the cross-copy differential's Rust side).
    #[command(hide = true, name = "numrepr-table")]
    NumreprTable {
        #[arg(long, default_value = "json")]
        format: String,
    },

    /// Print the build fact `subclass-possible(B)` of every `.ps` module under ROOT as
    /// one JSON line (`{"facts":"list,str","modules":N}`). Hidden: the machine interface the
    /// Vite / Next plugins call at build start, before the first module is transformed.
    #[command(hide = true, name = "prescan")]
    Prescan { root: String },

    /// The WASM production gate (TEST BUILDS ONLY): strip the `prod-exec` probes, probe
    /// globals, their exports and the probe map from an instrumented `.wasm`, writing
    /// the bytes the shipped build must have emitted (the strip-equality check).
    #[cfg(feature = "prod-exec")]
    #[command(hide = true, name = "prod-exec-strip")]
    ProdExecStrip { input: String, output: String },
}

/// The test-only cargo features this binary was built with (V7: a shipped `pyths`
/// has none, and the key is then ABSENT so the schema-1 line is byte-identical).
fn build_features() -> Vec<&'static str> {
    let mut f = Vec::new();
    if cfg!(feature = "prod-exec-cov") {
        f.push("prod-exec-cov");
    } else if cfg!(feature = "prod-exec") {
        f.push("prod-exec");
    }
    if cfg!(feature = "test-faults") {
        f.push("test-faults");
    }
    f
}

/// The one-line canonical JSON the evidence writer reads (keys sorted, no whitespace).
fn build_info_line() -> String {
    let features = build_features();
    let features_key = if features.is_empty() {
        String::new()
    } else {
        format!(
            "\"features\":[{}],",
            features
                .iter()
                .map(|f| format!("\"{f}\""))
                .collect::<Vec<_>>()
                .join(",")
        )
    };
    format!(
        "{{\"commit\":\"{}\",\"dirty\":{},{}\"name\":\"pythscribe\",\"schema\":1,\"version\":\"{}\"}}",
        env!("PYTHS_BUILD_COMMIT"),
        env!("PYTHS_BUILD_DIRTY") == "true",
        features_key,
        env!("CARGO_PKG_VERSION"),
    )
}

/// `numrepr-table --format loud-eval` (review m3b r1 S1): read `{"rows": [{"op", "args", "outcome"}]}`
/// on stdin (the `loud_pred_witnesses.json` value encoding) and print, per row, the loud kinds whose
/// RUST predicate holds (`numrepr_table::holding_kinds`), as one JSON array of arrays. The harness
/// compares it with the Python copy over GENERATED rows (the cross-copy differential).
fn loud_eval_stdin() -> Result<String, String> {
    use pyths_codegen_wasm::numrepr_table::{holding_kinds, PyOutcome, PyVal};
    use std::io::Read;

    fn val(v: &serde_json::Value) -> Result<PyVal, String> {
        let obj = v
            .as_object()
            .filter(|o| o.len() == 1)
            .ok_or(format!("not a value: {v}"))?;
        let (k, x) = obj.iter().next().expect("one key");
        Ok(match k.as_str() {
            "int" => {
                let s = x
                    .as_str()
                    .ok_or(format!("int must be a decimal string: {v}"))?;
                match s.parse::<i128>() {
                    Ok(n) => PyVal::Int(n),
                    Err(_)
                        if s.trim_start_matches('-')
                            .bytes()
                            .all(|b| b.is_ascii_digit()) =>
                    {
                        PyVal::BigInt(if s.starts_with('-') { -1 } else { 1 })
                    }
                    Err(_) => return Err(format!("bad int: {v}")),
                }
            }
            "float" => PyVal::Float(
                x.as_str()
                    .and_then(|s| s.parse().ok())
                    .ok_or(format!("bad float: {v}"))?,
            ),
            "bool" => PyVal::Bool(x.as_bool().ok_or(format!("bad bool: {v}"))?),
            "complex" => PyVal::Complex,
            _ => return Err(format!("unknown value kind: {v}")),
        })
    }
    let mut buf = String::new();
    std::io::stdin()
        .read_to_string(&mut buf)
        .map_err(|e| e.to_string())?;
    let doc: serde_json::Value = serde_json::from_str(&buf).map_err(|e| e.to_string())?;
    let rows = doc["rows"].as_array().ok_or("missing `rows`")?;
    let mut out = Vec::with_capacity(rows.len());
    for r in rows {
        let op = r["op"].as_str().ok_or(format!("row without `op`: {r}"))?;
        let args = r["args"]
            .as_array()
            .ok_or(format!("row without `args`: {r}"))?
            .iter()
            .map(val)
            .collect::<Result<Vec<_>, _>>()?;
        let o = &r["outcome"];
        let outcome = match (o.get("ok"), o.get("err").and_then(|e| e.as_str())) {
            (Some(v), None) => PyOutcome::Value(val(v)?),
            (None, Some(c)) => PyOutcome::Raised(c.to_string()),
            _ => return Err(format!("bad outcome: {r}")),
        };
        out.push(serde_json::json!(holding_kinds(op, &args, &outcome)));
    }
    Ok(serde_json::Value::Array(out).to_string())
}

#[derive(Subcommand)]
enum CacheAction {
    /// Print cache location and statistics.
    Status,
    /// Delete the entire cache (next compile will rebuild from scratch).
    Clear,
}

fn main() {
    let cli = Cli::parse();
    #[cfg(feature = "test-faults")]
    if let Some(f) = &cli.test_fault {
        // #584: a JS-emitter fault (`js_*`) is owned by pyths_codegen_js; every other name by
        // pyths_codegen_wasm (each registry refuses names it does not own).
        let set = if pyths_codegen_js::test_faults::FAULTS.contains(&f.as_str()) {
            pyths_codegen_js::test_faults::set_global(f)
        } else {
            pyths_codegen_wasm::test_faults::set_global(f)
        };
        if let Err(e) = set {
            eprintln!("error: {e}");
            std::process::exit(2);
        }
    }

    // Recursive-descent parsing and the codegen tree-walk both nest as deep as
    // the input allows. On the platform-default main-thread stack (~1 MiB on
    // Windows, ~8 MiB on Unix) a pathologically nested program overflows and
    // hard-crashes the process (`STATUS_STACK_OVERFLOW`) *before* the
    // recursion-depth guards (bound `MAX_PARSE_DEPTH` / `MAX_EMIT_DEPTH` = 1000)
    // can fire. Run the whole command on a worker thread with a large stack —
    // the same approach rustc and CPython use — so the guards are always
    // reached and reported as a clean diagnostic instead of a native crash.
    const STACK_SIZE: usize = 512 * 1024 * 1024; // 512 MiB reserved; committed lazily
    let worker = std::thread::Builder::new()
        .name("pyths-compile".into())
        .stack_size(STACK_SIZE)
        .spawn(move || run_cli(cli))
        .expect("failed to spawn compiler worker thread");

    // A panic inside the worker already printed its own message; surface a
    // non-zero exit rather than the default (which would still be non-zero but
    // via a different path). Any Err from run_cli is handled inside it.
    let code = worker.join().unwrap_or(101);
    std::process::exit(code);
}

/// Dispatch a parsed CLI invocation. Returns the process exit code. Runs on the
/// large-stack worker thread spawned by `main`.
fn run_cli(cli: Cli) -> i32 {
    let verbosity = if cli.quiet {
        Verbosity::Quiet
    } else if cli.verbose {
        Verbosity::Verbose
    } else {
        Verbosity::Normal
    };

    let result = match cli.command {
        Commands::Compile {
            file,
            output,
            stdout,
            sourcemap,
            no_sources_content,
            timings,
            dts,
            no_dts,
            target,
            watch,
            expand,
            react_refresh,
            emit_cert,
            force,
            emit_numrepr_trace,
            emit_deps,
            emit_placeholders,
            #[cfg(feature = "test-faults")]
            crm_mutant,
            engine,
            engine_project,
            engine_bindings,
            engine_bindings_out,
            build_facts,
        } => {
            // 609c D5: THE build facts, decided once before any emission.
            match commands::facts::facts_for_entry(
                std::path::Path::new(&file),
                build_facts.as_deref(),
            ) {
                Ok(f) => commands::facts::install(f, verbosity == Verbosity::Verbose),
                Err(e) => {
                    commands::output::error_summary(&format!("Error: {e}"));
                    return 2;
                }
            }
            #[allow(unused_mut)]
            let mut crm = commands::compile::CrmCompileOptions {
                emit_placeholders,
                ..Default::default()
            };
            #[cfg(feature = "test-faults")]
            if let Some(m) = &crm_mutant {
                match commands::splice::parse_mutant(m) {
                    Ok(x) => crm.splice.mutant = Some(x),
                    Err(e) => {
                        eprintln!("error: {e}");
                        std::process::exit(2);
                    }
                }
            }
            commands::compile::set_crm_compile_options(crm);
            let expand_mode = expand.map(Into::into);
            if engine_bindings {
                if engine.is_some()
                    || engine_project.is_some()
                    || watch
                    || emit_deps
                    || emit_cert
                    || stdout
                    || sourcemap
                {
                    eprintln!("error: --engine-bindings does not combine with --engine / --engine-project / --watch / --emit-cert / --stdout / --sourcemap");
                    std::process::exit(2);
                }
                commands::compile::run_engine_bindings(&file, target.as_deref())
            } else if let Some(target_fn) = engine_project.as_deref() {
                if engine.is_some() || watch || emit_cert || stdout || sourcemap {
                    eprintln!("error: --engine-project does not combine with --engine / --watch / --emit-cert / --stdout / --sourcemap");
                    std::process::exit(2);
                }
                commands::compile::run_engine_project(&file, target.as_deref(), target_fn)
            } else if let Some(spec) = engine.as_deref() {
                if watch || emit_cert || stdout || sourcemap {
                    eprintln!("error: --engine does not combine with --watch / --emit-cert / --stdout / --sourcemap");
                    std::process::exit(2);
                }
                commands::compile::run_engine(
                    &file,
                    output.as_deref(),
                    target.as_deref(),
                    spec,
                    force,
                    verbosity,
                    engine_bindings_out.as_deref(),
                )
            } else if watch {
                if emit_cert {
                    eprintln!("error: --emit-cert is not supported with --watch");
                    std::process::exit(2);
                }
                if emit_deps {
                    eprintln!("error: --emit-deps is not supported with --watch");
                    std::process::exit(2);
                }
                commands::compile::watch(
                    &file,
                    output.as_deref(),
                    sourcemap,
                    no_sources_content,
                    timings,
                    dts,
                    no_dts,
                    target.as_deref(),
                    expand_mode,
                    react_refresh,
                    force,
                    verbosity,
                )
            } else {
                commands::compile::run(
                    &file,
                    output.as_deref(),
                    stdout,
                    sourcemap,
                    no_sources_content,
                    timings,
                    dts,
                    no_dts,
                    target.as_deref(),
                    expand_mode,
                    react_refresh,
                    emit_cert,
                    force,
                    verbosity,
                    emit_numrepr_trace,
                    emit_deps,
                )
            }
        }
        Commands::Expand {
            file,
            output,
            verify,
        } => commands::expand::run(&file, output.as_deref(), verify, verbosity),
        Commands::Check { file, syntax_only } => {
            commands::check::run(&file, verbosity, syntax_only)
        }
        Commands::Run {
            file,
            explain,
            build_facts,
        } => match commands::facts::facts_for_entry(
            std::path::Path::new(&file),
            build_facts.as_deref(),
        ) {
            Ok(f) => {
                commands::facts::install(f, verbosity == Verbosity::Verbose);
                commands::run::run(&file, explain, verbosity)
            }
            Err(e) => Err(e.into()),
        },
        Commands::Init { name } => commands::init::run(name.as_deref(), verbosity),
        Commands::Test { path, verbose } => {
            // --verbose on Test subcommand overrides global
            let v = if verbose {
                Verbosity::Verbose
            } else {
                verbosity
            };
            commands::test::run(path.as_deref(), v)
        }
        Commands::Fmt {
            path,
            check,
            indent,
        } => commands::fmt::run(path.as_deref(), check, indent, verbosity),
        Commands::Lint { path } => commands::lint::run(path.as_deref(), verbosity),
        Commands::Bundle {
            entry,
            output,
            minify,
            sourcemap,
            no_sources_content,
        } => {
            // 609c D5: `pyths bundle` builds its module graph.
            commands::facts::install(
                commands::facts::facts_for_graph(std::path::Path::new(&entry)),
                verbosity == Verbosity::Verbose,
            );
            commands::bundle::run(
                &entry,
                output.as_deref(),
                minify,
                sourcemap,
                no_sources_content,
                verbosity,
            )
        }
        Commands::Prescan { root } => commands::facts::prescan(&root),
        Commands::Cache { action } => match action {
            CacheAction::Status => commands::cache::status(verbosity),
            CacheAction::Clear => commands::cache::clear(verbosity),
        },
        Commands::Licenses => commands::licenses::run(),
        Commands::LincCandidates => {
            use std::io::Read;
            let mut text = String::new();
            if std::io::stdin().read_to_string(&mut text).is_err() {
                return 2;
            }
            let names: Vec<String> = text
                .lines()
                .map(|l| l.trim().to_string())
                .filter(|l| !l.is_empty())
                .collect();
            print!("{}", pyths_codegen_js::linc::candidates_json(&names));
            Ok(())
        }
        Commands::CrmRuntime { out, check } => commands::crm_runtime::run(&out, check),
        Commands::Splice {
            input,
            output,
            check,
            blob_digest,
            crm_export_raw,
            crm_export_core,
            crm_blob,
            #[cfg(feature = "test-faults")]
            crm_mutant,
        } => {
            #[allow(unused_mut)]
            let mut mutant = None;
            #[cfg(feature = "test-faults")]
            if let Some(m) = &crm_mutant {
                match commands::splice::parse_mutant(m) {
                    Ok(x) => mutant = Some(x),
                    Err(e) => {
                        eprintln!("error: {e}");
                        std::process::exit(2);
                    }
                }
            }
            commands::splice::run(commands::splice::SpliceArgs {
                input,
                output,
                check,
                blob_digest,
                export_raw: crm_export_raw,
                export_core: crm_export_core,
                blob_dir: crm_blob,
                mutant,
            })
        }
        Commands::BuildInfo => {
            println!("{}", build_info_line());
            Ok(())
        }
        Commands::NumreprTable { format } => {
            match format.as_str() {
                "json" => println!("{}", pyths_codegen_wasm::numrepr_table::table_json()),
                "text" => print!("{}", pyths_codegen_wasm::numrepr_table::table_text()),
                "loud-rows" => print!("{}", pyths_codegen_wasm::numrepr_table::loud_rows_json()),
                "loud-eval" => match loud_eval_stdin() {
                    Ok(s) => println!("{s}"),
                    Err(e) => {
                        eprintln!("error: numrepr-table --format loud-eval: {e}");
                        std::process::exit(2);
                    }
                },
                other => {
                    eprintln!(
                        "error: unknown --format {other} (json | text | loud-rows | loud-eval)"
                    );
                    std::process::exit(2);
                }
            }
            Ok(())
        }
        Commands::OpTable => {
            println!("{}", pyths_codegen_wasm::optable_dump::table_json());
            Ok(())
        }
        #[cfg(feature = "prod-exec")]
        Commands::ProdExecStrip { input, output } => {
            (|| -> Result<(), Box<dyn std::error::Error>> {
                let bytes = std::fs::read(&input)?;
                let stripped = pyths_codegen_wasm::prod_exec::strip(&bytes)?;
                std::fs::write(&output, stripped)?;
                Ok(())
            })()
        }
    };

    if let Err(e) = result {
        commands::output::error_summary(&format!("Error: {}", e));
        return 1;
    }
    0
}
