// PythScribe runtime crate — holds the JS runtime files.
// The actual runtime is in the js/ directory.

// A1 (single source of truth): the runtime source lives in the npm package
// (../../../runtime/src/) and is embedded via runtime_package_files() below.
// The old runtime_js()/types_js()/operators_js()/core_js() accessors read a
// second, drifting js/ copy and had no callers — removed. The remaining
// crates/pyths_runtime/js/{runtime,operators}.js are thin re-export shims of
// runtime/src, kept only so the JS unit tests exercise the canonical runtime.

// ─── A0: materializable `node_modules/pyths-runtime` package ──────────
//
// `pyths run` compiles a `.ps` file to a `.mjs` and writes it to the OS
// temp dir, then spawns `node` on it directly. `codegen_inline` inlines
// the small helper functions, but stdlib imports (`from math import
// sqrt` etc.) still emit bare `import ... from "pyths-runtime/stdlib/
// math"` specifiers — Node has to actually resolve the `pyths-runtime`
// package from `node_modules` starting at the temp file's directory.
// Since nothing put a `pyths-runtime` package there, every stdlib
// import failed with ERR_MODULE_NOT_FOUND.
//
// Fix: embed the real npm package (`runtime/`) here as
// `include_str!` pairs, keyed by their path *relative to the package
// root* (i.e. matching `runtime/package.json`'s `exports` map exactly).
// `pyths_cli::commands::run` materializes these under
// `<temp_dir>/node_modules/pyths-runtime/...` before spawning node, so
// Node's normal upward `node_modules` resolution finds a real package.
// No specifier rewriting needed — this is exactly what `npm install
// pyths-runtime` would have produced.

/// `(path relative to the `pyths-runtime` package root, file contents)`
/// for every file the compiled output can import. Mirrors `runtime/`
/// (the published npm package) exactly — the `package.json` "exports"
/// map is the canonical list of what's reachable, plus the internal
/// files those entry points import.
pub fn runtime_package_files() -> &'static [(&'static str, &'static str)] {
    &[
        (
            "package.json",
            include_str!("../../../runtime/package.json"),
        ),
        ("README.md", include_str!("../../../runtime/README.md")),
        // #177: the asyncio shim lives at the package ROOT (exports map:
        // "./asyncio" -> "./asyncio.js") — omitting it made `import asyncio`
        // fail under `pyths run` while stdlib modules worked.
        ("asyncio.js", include_str!("../../../runtime/asyncio.js")),
        // Entry points + their internal (non-exported) dependencies.
        (
            "src/index.js",
            include_str!("../../../runtime/src/index.js"),
        ),
        ("src/core.js", include_str!("../../../runtime/src/core.js")),
        ("src/dom.js", include_str!("../../../runtime/src/dom.js")),
        (
            "src/react.js",
            include_str!("../../../runtime/src/react.js"),
        ),
        (
            "src/classes.js",
            include_str!("../../../runtime/src/classes.js"),
        ),
        (
            "src/runtime.js",
            include_str!("../../../runtime/src/runtime.js"),
        ),
        (
            "src/types.js",
            include_str!("../../../runtime/src/types.js"),
        ),
        (
            "src/operators.js",
            include_str!("../../../runtime/src/operators.js"),
        ),
        // A.4-U (R-U-L1/L5): the GENERATED Unicode tables (scripts/gen_ucd_tables.py):
        // ucd.js is imported by runtime.js/operators.js and the parsing stdlib
        // modules; ucd_norm.js only by stdlib/unicodedata.js.
        ("src/ucd.js", include_str!("../../../runtime/src/ucd.js")),
        (
            "src/ucd_norm.js",
            include_str!("../../../runtime/src/ucd_norm.js"),
        ),
        ("src/web.js", include_str!("../../../runtime/src/web.js")),
        (
            "src/web/index.js",
            include_str!("../../../runtime/src/web/index.js"),
        ),
        (
            "src/web/fetch.js",
            include_str!("../../../runtime/src/web/fetch.js"),
        ),
        (
            "src/web/storage.js",
            include_str!("../../../runtime/src/web/storage.js"),
        ),
        (
            "src/web/router.js",
            include_str!("../../../runtime/src/web/router.js"),
        ),
        (
            "src/utils/tenacity.js",
            include_str!("../../../runtime/src/utils/tenacity.js"),
        ),
        // #534 C6 (requirements §4.10 mechanisms 1-2b): THE refusal class (a leaf), the link table, the ONE
        // embedded-WASM loader and the GENERATED correctly rounded routine modules (`pyths crm-runtime`).
        // No core file imports anything under crm/: only an emitted program that links a routine loads it.
        (
            "src/refused.js",
            include_str!("../../../runtime/src/refused.js"),
        ),
        (
            "src/crm_link.js",
            include_str!("../../../runtime/src/crm_link.js"),
        ),
        (
            "src/crm/_load.js",
            include_str!("../../../runtime/src/crm/_load.js"),
        ),
        (
            "src/crm/exp.js",
            include_str!("../../../runtime/src/crm/exp.js"),
        ),
        (
            "src/crm/log.js",
            include_str!("../../../runtime/src/crm/log.js"),
        ),
        (
            "src/crm/log2.js",
            include_str!("../../../runtime/src/crm/log2.js"),
        ),
        (
            "src/crm/log10.js",
            include_str!("../../../runtime/src/crm/log10.js"),
        ),
        (
            "src/crm/sin.js",
            include_str!("../../../runtime/src/crm/sin.js"),
        ),
        (
            "src/crm/cos.js",
            include_str!("../../../runtime/src/crm/cos.js"),
        ),
        (
            "src/crm/tan.js",
            include_str!("../../../runtime/src/crm/tan.js"),
        ),
        (
            "src/crm/asin.js",
            include_str!("../../../runtime/src/crm/asin.js"),
        ),
        (
            "src/crm/acos.js",
            include_str!("../../../runtime/src/crm/acos.js"),
        ),
        (
            "src/crm/atan.js",
            include_str!("../../../runtime/src/crm/atan.js"),
        ),
        (
            "src/crm/atan2.js",
            include_str!("../../../runtime/src/crm/atan2.js"),
        ),
        (
            "src/crm/pow.js",
            include_str!("../../../runtime/src/crm/pow.js"),
        ),
        // Standard library — one exports entry per module, plus the
        // barrel `stdlib/index.js` (not individually exported, but kept
        // for parity / any `pyths-runtime/stdlib` bulk import).
        (
            "src/stdlib/index.js",
            include_str!("../../../runtime/src/stdlib/index.js"),
        ),
        (
            "src/stdlib/math.js",
            include_str!("../../../runtime/src/stdlib/math.js"),
        ),
        (
            "src/stdlib/operator.js",
            include_str!("../../../runtime/src/stdlib/operator.js"),
        ),
        (
            "src/stdlib/json.js",
            include_str!("../../../runtime/src/stdlib/json.js"),
        ),
        (
            "src/stdlib/itertools.js",
            include_str!("../../../runtime/src/stdlib/itertools.js"),
        ),
        (
            "src/stdlib/functools.js",
            include_str!("../../../runtime/src/stdlib/functools.js"),
        ),
        (
            "src/stdlib/collections.js",
            include_str!("../../../runtime/src/stdlib/collections.js"),
        ),
        (
            "src/stdlib/random.js",
            include_str!("../../../runtime/src/stdlib/random.js"),
        ),
        (
            "src/stdlib/datetime.js",
            include_str!("../../../runtime/src/stdlib/datetime.js"),
        ),
        (
            "src/stdlib/re.js",
            include_str!("../../../runtime/src/stdlib/re.js"),
        ),
        (
            "src/stdlib/decimal.js",
            include_str!("../../../runtime/src/stdlib/decimal.js"),
        ),
        (
            "src/stdlib/fractions.js",
            include_str!("../../../runtime/src/stdlib/fractions.js"),
        ),
        (
            "src/stdlib/copy.js",
            include_str!("../../../runtime/src/stdlib/copy.js"),
        ),
        (
            "src/stdlib/string.js",
            include_str!("../../../runtime/src/stdlib/string.js"),
        ),
        (
            "src/stdlib/heapq.js",
            include_str!("../../../runtime/src/stdlib/heapq.js"),
        ),
        (
            "src/stdlib/bisect.js",
            include_str!("../../../runtime/src/stdlib/bisect.js"),
        ),
        (
            "src/stdlib/sys.js",
            include_str!("../../../runtime/src/stdlib/sys.js"),
        ),
        (
            "src/stdlib/cmath.js",
            include_str!("../../../runtime/src/stdlib/cmath.js"),
        ),
        (
            "src/stdlib/unicodedata.js",
            include_str!("../../../runtime/src/stdlib/unicodedata.js"),
        ),
        (
            "src/stdlib/types.js",
            include_str!("../../../runtime/src/stdlib/types.js"),
        ),
        // THE runtime tier of the inclusion table and the module facades (GENERATED: scripts/gen_linc.py).
        (
            "src/linc_table.js",
            include_str!("../../../runtime/src/linc_table.js"),
        ),
        (
            "src/stdlib/bisect.facade.js",
            include_str!("../../../runtime/src/stdlib/bisect.facade.js"),
        ),
        (
            "src/stdlib/cmath.facade.js",
            include_str!("../../../runtime/src/stdlib/cmath.facade.js"),
        ),
        (
            "src/stdlib/collections.facade.js",
            include_str!("../../../runtime/src/stdlib/collections.facade.js"),
        ),
        (
            "src/stdlib/copy.facade.js",
            include_str!("../../../runtime/src/stdlib/copy.facade.js"),
        ),
        (
            "src/stdlib/datetime.facade.js",
            include_str!("../../../runtime/src/stdlib/datetime.facade.js"),
        ),
        (
            "src/stdlib/decimal.facade.js",
            include_str!("../../../runtime/src/stdlib/decimal.facade.js"),
        ),
        (
            "src/stdlib/fractions.facade.js",
            include_str!("../../../runtime/src/stdlib/fractions.facade.js"),
        ),
        (
            "src/stdlib/functools.facade.js",
            include_str!("../../../runtime/src/stdlib/functools.facade.js"),
        ),
        (
            "src/stdlib/heapq.facade.js",
            include_str!("../../../runtime/src/stdlib/heapq.facade.js"),
        ),
        (
            "src/stdlib/itertools.facade.js",
            include_str!("../../../runtime/src/stdlib/itertools.facade.js"),
        ),
        (
            "src/stdlib/json.facade.js",
            include_str!("../../../runtime/src/stdlib/json.facade.js"),
        ),
        (
            "src/stdlib/math.facade.js",
            include_str!("../../../runtime/src/stdlib/math.facade.js"),
        ),
        (
            "src/stdlib/operator.facade.js",
            include_str!("../../../runtime/src/stdlib/operator.facade.js"),
        ),
        (
            "src/stdlib/random.facade.js",
            include_str!("../../../runtime/src/stdlib/random.facade.js"),
        ),
        (
            "src/stdlib/re.facade.js",
            include_str!("../../../runtime/src/stdlib/re.facade.js"),
        ),
        (
            "src/stdlib/string.facade.js",
            include_str!("../../../runtime/src/stdlib/string.facade.js"),
        ),
        (
            "src/stdlib/sys.facade.js",
            include_str!("../../../runtime/src/stdlib/sys.facade.js"),
        ),
        (
            "src/stdlib/types.facade.js",
            include_str!("../../../runtime/src/stdlib/types.facade.js"),
        ),
        (
            "src/stdlib/unicodedata.facade.js",
            include_str!("../../../runtime/src/stdlib/unicodedata.facade.js"),
        ),
        // DX-4 (step-into): the sibling identity ignore-list maps — one per
        // shipped `.js` above, so the materialized package mirrors the npm
        // package exactly and DevTools can ignore-list the runtime wherever
        // it is served from. Generated + guarded by
        // `crates/pyths_cli/tests/runtime_maps.rs`.
        (
            "asyncio.js.map",
            include_str!("../../../runtime/asyncio.js.map"),
        ),
        (
            "src/index.js.map",
            include_str!("../../../runtime/src/index.js.map"),
        ),
        (
            "src/core.js.map",
            include_str!("../../../runtime/src/core.js.map"),
        ),
        (
            "src/dom.js.map",
            include_str!("../../../runtime/src/dom.js.map"),
        ),
        (
            "src/react.js.map",
            include_str!("../../../runtime/src/react.js.map"),
        ),
        (
            "src/classes.js.map",
            include_str!("../../../runtime/src/classes.js.map"),
        ),
        (
            "src/runtime.js.map",
            include_str!("../../../runtime/src/runtime.js.map"),
        ),
        (
            "src/types.js.map",
            include_str!("../../../runtime/src/types.js.map"),
        ),
        (
            "src/operators.js.map",
            include_str!("../../../runtime/src/operators.js.map"),
        ),
        (
            "src/web.js.map",
            include_str!("../../../runtime/src/web.js.map"),
        ),
        (
            "src/web/index.js.map",
            include_str!("../../../runtime/src/web/index.js.map"),
        ),
        (
            "src/web/fetch.js.map",
            include_str!("../../../runtime/src/web/fetch.js.map"),
        ),
        (
            "src/web/storage.js.map",
            include_str!("../../../runtime/src/web/storage.js.map"),
        ),
        (
            "src/web/router.js.map",
            include_str!("../../../runtime/src/web/router.js.map"),
        ),
        (
            "src/utils/tenacity.js.map",
            include_str!("../../../runtime/src/utils/tenacity.js.map"),
        ),
        (
            "src/refused.js.map",
            include_str!("../../../runtime/src/refused.js.map"),
        ),
        (
            "src/crm_link.js.map",
            include_str!("../../../runtime/src/crm_link.js.map"),
        ),
        (
            "src/crm/_load.js.map",
            include_str!("../../../runtime/src/crm/_load.js.map"),
        ),
        (
            "src/crm/exp.js.map",
            include_str!("../../../runtime/src/crm/exp.js.map"),
        ),
        (
            "src/crm/log.js.map",
            include_str!("../../../runtime/src/crm/log.js.map"),
        ),
        (
            "src/crm/log2.js.map",
            include_str!("../../../runtime/src/crm/log2.js.map"),
        ),
        (
            "src/crm/log10.js.map",
            include_str!("../../../runtime/src/crm/log10.js.map"),
        ),
        (
            "src/crm/sin.js.map",
            include_str!("../../../runtime/src/crm/sin.js.map"),
        ),
        (
            "src/crm/cos.js.map",
            include_str!("../../../runtime/src/crm/cos.js.map"),
        ),
        (
            "src/crm/tan.js.map",
            include_str!("../../../runtime/src/crm/tan.js.map"),
        ),
        (
            "src/crm/asin.js.map",
            include_str!("../../../runtime/src/crm/asin.js.map"),
        ),
        (
            "src/crm/acos.js.map",
            include_str!("../../../runtime/src/crm/acos.js.map"),
        ),
        (
            "src/crm/atan.js.map",
            include_str!("../../../runtime/src/crm/atan.js.map"),
        ),
        (
            "src/crm/atan2.js.map",
            include_str!("../../../runtime/src/crm/atan2.js.map"),
        ),
        (
            "src/crm/pow.js.map",
            include_str!("../../../runtime/src/crm/pow.js.map"),
        ),
        (
            "src/stdlib/index.js.map",
            include_str!("../../../runtime/src/stdlib/index.js.map"),
        ),
        (
            "src/stdlib/math.js.map",
            include_str!("../../../runtime/src/stdlib/math.js.map"),
        ),
        (
            "src/stdlib/operator.js.map",
            include_str!("../../../runtime/src/stdlib/operator.js.map"),
        ),
        (
            "src/stdlib/json.js.map",
            include_str!("../../../runtime/src/stdlib/json.js.map"),
        ),
        (
            "src/stdlib/itertools.js.map",
            include_str!("../../../runtime/src/stdlib/itertools.js.map"),
        ),
        (
            "src/stdlib/functools.js.map",
            include_str!("../../../runtime/src/stdlib/functools.js.map"),
        ),
        (
            "src/stdlib/collections.js.map",
            include_str!("../../../runtime/src/stdlib/collections.js.map"),
        ),
        (
            "src/stdlib/random.js.map",
            include_str!("../../../runtime/src/stdlib/random.js.map"),
        ),
        (
            "src/stdlib/datetime.js.map",
            include_str!("../../../runtime/src/stdlib/datetime.js.map"),
        ),
        (
            "src/stdlib/re.js.map",
            include_str!("../../../runtime/src/stdlib/re.js.map"),
        ),
        (
            "src/stdlib/decimal.js.map",
            include_str!("../../../runtime/src/stdlib/decimal.js.map"),
        ),
        (
            "src/stdlib/fractions.js.map",
            include_str!("../../../runtime/src/stdlib/fractions.js.map"),
        ),
        (
            "src/stdlib/copy.js.map",
            include_str!("../../../runtime/src/stdlib/copy.js.map"),
        ),
        (
            "src/stdlib/string.js.map",
            include_str!("../../../runtime/src/stdlib/string.js.map"),
        ),
        (
            "src/stdlib/heapq.js.map",
            include_str!("../../../runtime/src/stdlib/heapq.js.map"),
        ),
        (
            "src/stdlib/bisect.js.map",
            include_str!("../../../runtime/src/stdlib/bisect.js.map"),
        ),
        (
            "src/stdlib/sys.js.map",
            include_str!("../../../runtime/src/stdlib/sys.js.map"),
        ),
        (
            "src/stdlib/cmath.js.map",
            include_str!("../../../runtime/src/stdlib/cmath.js.map"),
        ),
        (
            "src/stdlib/unicodedata.js.map",
            include_str!("../../../runtime/src/stdlib/unicodedata.js.map"),
        ),
        (
            "src/ucd.js.map",
            include_str!("../../../runtime/src/ucd.js.map"),
        ),
        (
            "src/ucd_norm.js.map",
            include_str!("../../../runtime/src/ucd_norm.js.map"),
        ),
        (
            "src/stdlib/types.js.map",
            include_str!("../../../runtime/src/stdlib/types.js.map"),
        ),
        // the generated files' identity maps.
        (
            "src/linc_table.js.map",
            include_str!("../../../runtime/src/linc_table.js.map"),
        ),
        (
            "src/stdlib/bisect.facade.js.map",
            include_str!("../../../runtime/src/stdlib/bisect.facade.js.map"),
        ),
        (
            "src/stdlib/cmath.facade.js.map",
            include_str!("../../../runtime/src/stdlib/cmath.facade.js.map"),
        ),
        (
            "src/stdlib/collections.facade.js.map",
            include_str!("../../../runtime/src/stdlib/collections.facade.js.map"),
        ),
        (
            "src/stdlib/copy.facade.js.map",
            include_str!("../../../runtime/src/stdlib/copy.facade.js.map"),
        ),
        (
            "src/stdlib/datetime.facade.js.map",
            include_str!("../../../runtime/src/stdlib/datetime.facade.js.map"),
        ),
        (
            "src/stdlib/decimal.facade.js.map",
            include_str!("../../../runtime/src/stdlib/decimal.facade.js.map"),
        ),
        (
            "src/stdlib/fractions.facade.js.map",
            include_str!("../../../runtime/src/stdlib/fractions.facade.js.map"),
        ),
        (
            "src/stdlib/functools.facade.js.map",
            include_str!("../../../runtime/src/stdlib/functools.facade.js.map"),
        ),
        (
            "src/stdlib/heapq.facade.js.map",
            include_str!("../../../runtime/src/stdlib/heapq.facade.js.map"),
        ),
        (
            "src/stdlib/itertools.facade.js.map",
            include_str!("../../../runtime/src/stdlib/itertools.facade.js.map"),
        ),
        (
            "src/stdlib/json.facade.js.map",
            include_str!("../../../runtime/src/stdlib/json.facade.js.map"),
        ),
        (
            "src/stdlib/math.facade.js.map",
            include_str!("../../../runtime/src/stdlib/math.facade.js.map"),
        ),
        (
            "src/stdlib/operator.facade.js.map",
            include_str!("../../../runtime/src/stdlib/operator.facade.js.map"),
        ),
        (
            "src/stdlib/random.facade.js.map",
            include_str!("../../../runtime/src/stdlib/random.facade.js.map"),
        ),
        (
            "src/stdlib/re.facade.js.map",
            include_str!("../../../runtime/src/stdlib/re.facade.js.map"),
        ),
        (
            "src/stdlib/string.facade.js.map",
            include_str!("../../../runtime/src/stdlib/string.facade.js.map"),
        ),
        (
            "src/stdlib/sys.facade.js.map",
            include_str!("../../../runtime/src/stdlib/sys.facade.js.map"),
        ),
        (
            "src/stdlib/types.facade.js.map",
            include_str!("../../../runtime/src/stdlib/types.facade.js.map"),
        ),
        (
            "src/stdlib/unicodedata.facade.js.map",
            include_str!("../../../runtime/src/stdlib/unicodedata.facade.js.map"),
        ),
    ]
}

/// Write [`runtime_package_files`] out under `<node_modules_parent>/
/// node_modules/pyths-runtime/...`, creating directories as needed.
/// Write-if-changed: skips the write when the file on disk already has
/// identical contents, so repeated `pyths run` invocations (or parallel
/// test processes sharing the OS temp dir) don't churn mtimes or race
/// on a write neither of them actually needs to make.
pub fn materialize_runtime_package(node_modules_parent: &std::path::Path) -> std::io::Result<()> {
    let pkg_root = node_modules_parent
        .join("node_modules")
        .join("pyths-runtime");
    for (rel_path, contents) in runtime_package_files() {
        let dest = pkg_root.join(rel_path);
        if let Some(parent) = dest.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let needs_write = match std::fs::read(&dest) {
            Ok(existing) => existing != contents.as_bytes(),
            Err(_) => true,
        };
        if needs_write {
            std::fs::write(&dest, contents)?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// #177 regression guard: every target of the package.json "exports" map
    /// must be present in `runtime_package_files()`, or the corresponding
    /// specifier fails with ERR_MODULE_NOT_FOUND under `pyths run` (that is
    /// exactly how "./asyncio" and "./stdlib/operator" slipped through).
    /// Hand-parse the embedded package.json to avoid a serde dependency:
    /// inside the "exports" object, every value is a "./path.js" string.
    #[test]
    fn exports_map_fully_materialized() {
        let listed: std::collections::HashSet<&str> =
            runtime_package_files().iter().map(|(p, _)| *p).collect();
        let pkg = runtime_package_files()
            .iter()
            .find(|(p, _)| *p == "package.json")
            .expect("package.json embedded")
            .1;
        let exports_start = pkg.find("\"exports\"").expect("exports map present");
        let body = &pkg[exports_start..];
        let end = body
            .find("},")
            .or_else(|| body.find("}\n"))
            .unwrap_or(body.len());
        let mut checked = 0;
        for cap in body[..end].split('"') {
            if let Some(rel) = cap.strip_prefix("./") {
                // #534 C6: a subpath PATTERN target (`./src/crm/*.js`) must match >= 1 materialized file.
                if let Some((pre, suf)) = rel.split_once('*') {
                    if !suf.ends_with(".js") {
                        continue; // the pattern KEY (`./crm/*`), not its target
                    }
                    assert!(
                        listed
                            .iter()
                            .any(|p| p.starts_with(pre) && p.ends_with(suf) && p.len() > pre.len() + suf.len()),
                        "exports-map pattern target {rel} matches no file of runtime_package_files()"
                    );
                    checked += 1;
                    continue;
                }
                if rel.ends_with(".js") {
                    assert!(
                        listed.contains(rel),
                        "exports-map target {} is not materialized by runtime_package_files()",
                        rel
                    );
                    checked += 1;
                }
            }
        }
        assert!(
            checked >= 20,
            "exports parse looks broken (only {} targets found)",
            checked
        );
    }

    /// DX-4 drift guard: every materialized `.js` must carry its sibling
    /// identity ignore-list `.js.map` (and that map must mark itself
    /// ignore-listed) — adding a runtime module without its map would ship a
    /// file DevTools steps INTO, silently regressing the step-into DX.
    #[test]
    fn every_js_has_ignore_listed_sibling_map() {
        let files = runtime_package_files();
        let listed: std::collections::HashSet<&str> = files.iter().map(|(p, _)| *p).collect();
        for (path, _) in files {
            if !path.ends_with(".js") {
                continue;
            }
            let map_path = format!("{}.map", path);
            assert!(
                listed.contains(map_path.as_str()),
                "{} has no sibling {} in runtime_package_files()",
                path,
                map_path
            );
            let map = files.iter().find(|(p, _)| *p == map_path).unwrap().1;
            assert!(
                map.contains("\"ignoreList\":[0]") && map.contains("\"x_google_ignoreList\":[0]"),
                "{} is not an ignore-list identity map",
                map_path
            );
        }
    }
}
