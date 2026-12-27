//! `pyths crm-runtime --out <dir> [--check]` (hidden; #534 C6, requirements §4.10 mechanism 1): writes the
//! GENERATED JS runtime routine modules `<dir>/<f>.js` (+ their DX-4 identity `.js.map`) from the EMBEDDED blob,
//! one per §3.1 routine. `--check` regenerates in memory and byte-compares, decodes every committed payload and
//! re-runs the publish gate on it (zero imports, exactly one export `__crm_<f>`, the notices section, the
//! header sha256), and refuses any other file in `<dir>` except the hand-written loader `_load.js` (+ map) —
//! the gate `crm-js-fresh` (NC-C23).

use std::path::{Path, PathBuf};

use pyths_codegen_js::sourcemap::identity_ignore_map;
use pyths_codegen_wasm::crm::{self, runtime_js, Blob};

/// The hand-written files that live beside the generated ones.
const HAND_WRITTEN: &[&str] = &["_load.js", "_load.js.map"];

/// The final file text (`routine_js` + the DX-4 trailer) and its identity map, exactly as
/// `crates/pyths_cli/tests/runtime_maps.rs` derives them.
pub fn generated_pair(f: &str, blob: &Blob) -> Result<(String, String), String> {
    let body = runtime_js::routine_js(f, blob)?;
    let name = format!("{f}.js");
    let js = format!("{body}\n\n//# sourceMappingURL={name}.map\n");
    let map = format!("{}\n", identity_ignore_map(&js, &name));
    Ok((js, map))
}

/// The problems of one committed routine file's PAYLOAD (independent of the byte comparison): it decodes, its
/// sha256 is the header's, it passes the publish gate, it has no import and exactly the one export.
pub fn payload_problems(f: &str, text: &str, blob: &Blob) -> Vec<String> {
    let mut p = vec![];
    let Some(b64) = runtime_js::payload_of(text) else {
        return vec![format!("{f}: no `const B = \"...\"` payload line")];
    };
    let bytes = match runtime_js::base64_decode(b64) {
        Ok(b) => b,
        Err(e) => return vec![format!("{f}: the payload does not decode: {e}")],
    };
    let sha = crm::sha256::hex(&bytes);
    if runtime_js::header_sha_of(text) != Some(sha.as_str()) {
        p.push(format!(
            "{f}: the payload's sha256 {sha} is not the header's {:?}",
            runtime_js::header_sha_of(text)
        ));
    }
    match crm::verify_final_with(&bytes, blob) {
        Ok(fin) => {
            if !fin.imports().is_empty() {
                p.push(format!("{f}: the module has imports {:?}", fin.imports()));
            }
        }
        Err(v) => p.push(format!("{f}: verify_final RED: {}", v.join("; "))),
    }
    match crm::splice::export_and_import_names(&bytes) {
        Ok((exports, imports)) => {
            if !imports.is_empty() {
                p.push(format!("{f}: the module imports {imports:?}"));
            }
            if exports != vec![format!("__crm_{f}")] {
                p.push(format!(
                    "{f}: exports {exports:?}, expected exactly [\"__crm_{f}\"]"
                ));
            }
        }
        Err(e) => p.push(format!("{f}: the module does not parse: {e}")),
    }
    p
}

pub fn run(out: &str, check: bool) -> Result<(), Box<dyn std::error::Error>> {
    let dir = PathBuf::from(out);
    let blob = Blob::embedded();
    let mut problems: Vec<String> = vec![];
    let mut expected: Vec<String> = HAND_WRITTEN.iter().map(|s| s.to_string()).collect();
    for f in runtime_js::runtime_routines() {
        let (js, map) = generated_pair(f, blob)?;
        let js_path = dir.join(format!("{f}.js"));
        let map_path = dir.join(format!("{f}.js.map"));
        expected.push(format!("{f}.js"));
        expected.push(format!("{f}.js.map"));
        if check {
            match std::fs::read_to_string(&js_path) {
                Ok(now) => {
                    if now != js {
                        problems.push(format!(
                            "{f}: {} differs from the generated text (stale or edited; regenerate with `pyths crm-runtime --out {out}`)",
                            js_path.display()
                        ));
                    }
                    problems.extend(payload_problems(f, &now, blob));
                }
                Err(e) => problems.push(format!("{f}: {}: {e}", js_path.display())),
            }
            match std::fs::read_to_string(&map_path) {
                Ok(now) if now == map => {}
                Ok(_) => problems.push(format!("{f}: {} is stale", map_path.display())),
                Err(e) => problems.push(format!("{f}: {}: {e}", map_path.display())),
            }
        } else {
            std::fs::create_dir_all(&dir)?;
            write(&js_path, &js)?;
            write(&map_path, &map)?;
        }
    }
    if check {
        if let Ok(rd) = std::fs::read_dir(&dir) {
            for e in rd.flatten() {
                let n = e.file_name().to_string_lossy().to_string();
                if !expected.contains(&n) {
                    problems.push(format!("an unexpected file {}", e.path().display()));
                }
            }
        }
        if !problems.is_empty() {
            return Err(format!("crm-js-fresh RED:\n  {}", problems.join("\n  ")).into());
        }
        println!(
            "crm-js-fresh: {} routine modules fresh (crm-blob {})",
            runtime_js::runtime_routines().len(),
            runtime_js::crm_blob_digest(blob)
        );
    }
    Ok(())
}

fn write(path: &Path, text: &str) -> Result<(), Box<dyn std::error::Error>> {
    super::safewrite::write_user_named(path, text.as_bytes())
}
