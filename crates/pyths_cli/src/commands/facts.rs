//! 609c (spec 15-10-26-lib-builtin-subclass) D5 — the CLI's half of the build fact
//! `subclass-possible(B)`: which modules form "the build" for each driver, and the ONE pre-scan
//! over them (`pyths_codegen_js::build_facts`).
//!
//! * `pyths compile FILE` / `pyths run FILE` / `pyths test`: the PROJECT when the file sits under
//!   a `pyths.toml` (every `.ps` module under that root, the root the cache already computes),
//!   otherwise the file itself (its own scan is ORed in by the codegen). An explicit
//!   `--build-facts SPEC` (the plugins' channel) is unioned in.
//! * `pyths bundle ENTRY`: the module graph reachable from the entry.
//! * `pyths prescan ROOT`: print the facts of every `.ps` module under ROOT as one JSON line (the
//!   Vite / Next plugins run it at build start and dev-server start, before the first transform).
//!
//! A module compiled in ANOTHER build is covered at run time by the I7′ load-time registry.

use pyths_codegen_js::build_facts::{self, BuildFacts, ModuleScan};
use std::path::{Path, PathBuf};

/// Directories never part of a project's module set (build output, dependencies, VCS, caches).
const SKIP_DIRS: &[&str] = &[
    "node_modules",
    "target",
    ".git",
    "dist",
    "build",
    ".next",
    ".pyths",
    "__pycache__",
    ".venv",
    "venv",
];

/// Every `.ps` / `.psc` source under `root` (depth-first, skipping SKIP_DIRS and dot-dirs).
pub fn project_sources(root: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(d) = stack.pop() {
        let Ok(rd) = std::fs::read_dir(&d) else {
            continue;
        };
        let mut entries: Vec<_> = rd.flatten().collect();
        entries.sort_by_key(|e| e.file_name());
        for e in entries {
            let p = e.path();
            let name = e.file_name().to_string_lossy().to_string();
            let Ok(ft) = e.file_type() else { continue };
            if ft.is_dir() {
                if !name.starts_with('.') && !SKIP_DIRS.contains(&name.as_str()) {
                    stack.push(p);
                }
            } else if ft.is_file() && (name.ends_with(".ps") || name.ends_with(".psc")) {
                out.push(p);
            }
        }
    }
    out.sort();
    out
}

fn scan_file(p: &Path) -> Option<(String, ModuleScan)> {
    let raw = std::fs::read_to_string(p).ok()?;
    let src = if p.extension().is_some_and(|e| e == "psc") {
        let config = pyths_config::load_or_default();
        pyths_expand::expand_with_config(&raw, &config.expand.dictionary, &config.expand.idioms)
    } else {
        raw
    };
    // A module that does not parse sets no fact here; its own compile reports the error.
    let module = pyths_parser::parse(&src).ok()?;
    let stem = p.file_stem()?.to_string_lossy().to_string();
    Some((stem, build_facts::scan_module(&module)))
}

/// The facts of a set of module files.
pub fn facts_of(files: &[PathBuf]) -> BuildFacts {
    let scans: Vec<(String, ModuleScan)> = files.iter().filter_map(|p| scan_file(p)).collect();
    build_facts::combine(&scans)
}

/// The project root of `source` iff a `pyths.toml` marks one (a bare directory is no project).
pub fn marked_project_root(source: &Path) -> Option<PathBuf> {
    let start = source
        .canonicalize()
        .ok()
        .and_then(|c| c.parent().map(Path::to_path_buf))?;
    let mut walk = start;
    loop {
        if walk.join("pyths.toml").is_file() {
            return Some(walk);
        }
        if !walk.pop() {
            return None;
        }
    }
}

/// THE build facts of a single-entry driver (compile / run / test): the marked project's modules,
/// or the entry file itself, unioned with an explicit `--build-facts`. The entry file is ALWAYS
/// part of its build: every emission DERIVED from it (the js+wasm glue's JS twins are compiled from
/// a reduced module holding only the WASM-routed defs, 609c M3) must read the same facts as the
/// module itself, never the reduced module's own (empty) scan.
pub fn facts_for_entry(source: &Path, explicit: Option<&str>) -> Result<BuildFacts, String> {
    let mut f = match marked_project_root(source) {
        Some(root) => facts_of(&project_sources(&root)),
        None => BuildFacts::none(),
    };
    if source.is_file() {
        f.union(&facts_of(&[source.to_path_buf()]));
    }
    if let Some(spec) = explicit {
        f.union(&BuildFacts::parse_spec(spec)?);
    }
    Ok(f)
}

/// The module graph of `entry` (bundle): local `import` / `from … import` targets that exist as
/// sibling `.ps` files, followed transitively.
pub fn facts_for_graph(entry: &Path) -> BuildFacts {
    let mut seen: Vec<PathBuf> = Vec::new();
    let mut queue = vec![entry.to_path_buf()];
    while let Some(p) = queue.pop() {
        let c = p.canonicalize().unwrap_or(p.clone());
        if seen.contains(&c) {
            continue;
        }
        seen.push(c.clone());
        let Ok(src) = std::fs::read_to_string(&c) else {
            continue;
        };
        let Ok(module) = pyths_parser::parse(&src) else {
            continue;
        };
        let dir = c.parent().map(Path::to_path_buf).unwrap_or_default();
        for s in &module.body {
            let (mods, level): (Vec<String>, u32) = match &s.kind {
                pyths_syntax::ast::StmtKind::ImportFrom {
                    module,
                    level,
                    names,
                } => {
                    if module.is_empty() {
                        (names.iter().map(|a| a.name.clone()).collect(), *level)
                    } else {
                        (vec![module.clone()], *level)
                    }
                }
                pyths_syntax::ast::StmtKind::Import { names } => (
                    names.iter().map(|a| a.module_path().to_string()).collect(),
                    0,
                ),
                _ => continue,
            };
            for m in mods {
                let mut base = dir.clone();
                for _ in 1..level.max(1) {
                    base.pop();
                }
                let rel = m.replace('.', "/");
                for cand in [
                    base.join(format!("{rel}.ps")),
                    base.join(format!("{rel}.psc")),
                ] {
                    if cand.is_file() {
                        queue.push(cand);
                    }
                }
            }
        }
    }
    facts_of(&seen)
}

/// `pyths prescan ROOT`: the facts of every `.ps` module under ROOT (or of the one file ROOT),
/// one JSON line.
pub fn prescan(root: &str) -> Result<(), Box<dyn std::error::Error>> {
    let r = Path::new(root);
    let files = if r.is_dir() {
        project_sources(r)
    } else if r.is_file() {
        vec![r.to_path_buf()] // one module (a single-file build)
    } else {
        return Err(format!("prescan: `{root}` is not a directory or a file").into());
    };
    let f = facts_of(&files);
    println!(
        "{{\"facts\":\"{}\",\"modules\":{}}}",
        f.to_spec(),
        files.len()
    );
    Ok(())
}

/// Install `f` for this process's emissions and log it in verbose mode.
pub fn install(f: BuildFacts, verbose: bool) {
    if verbose {
        eprintln!("build facts: subclass-possible = {}", f.to_spec());
    }
    build_facts::set_build_facts(Some(f));
}
