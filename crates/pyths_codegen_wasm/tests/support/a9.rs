//! Shared helpers for the A9 capability-certificate tests (`capability_cert.rs`,
//! `capability_cert_t13.rs`): the kernel corpora, and the host-import injector
//! used by the negative controls.

#![allow(dead_code)]

use std::path::{Path, PathBuf};

use wasm_encoder::reencode::{utils, Error, Reencode};
use wasm_encoder::{EntityType, ImportSection, SectionId, ValType};

pub fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn ps_files(dir: &Path, out: &mut Vec<PathBuf>) {
    let mut entries: Vec<PathBuf> = std::fs::read_dir(dir)
        .unwrap_or_else(|e| panic!("corpus dir {} unreadable: {e}", dir.display()))
        .map(|e| e.unwrap().path())
        .collect();
    entries.sort();
    for p in entries {
        if p.is_dir() {
            ps_files(&p, out);
        } else if p.extension().is_some_and(|x| x == "ps") {
            out.push(p);
        }
    }
}

/// The `@wasm` kernels of `demos/wasm_features_demo.ipynb`: each decorated
/// top-level def, decorator line dropped (as the pip build hands it to the
/// compiler), `import math` prepended when the body uses `math.`.
pub fn demo_kernels() -> Vec<(String, String)> {
    let path = repo().join("demos/wasm_features_demo.ipynb");
    let nb: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&path).expect("demo notebook")).unwrap();
    let mut out = Vec::new();
    for cell in nb["cells"].as_array().unwrap() {
        if cell["cell_type"] != "code" {
            continue;
        }
        let src: String = match &cell["source"] {
            serde_json::Value::Array(a) => a.iter().map(|l| l.as_str().unwrap()).collect(),
            serde_json::Value::String(s) => s.clone(),
            _ => continue,
        };
        let lines: Vec<&str> = src.split('\n').collect();
        let mut i = 0;
        while i < lines.len() {
            if lines[i].starts_with("@wasm") {
                let mut j = i + 1;
                let mut body = vec![lines[j]];
                j += 1;
                while j < lines.len()
                    && (lines[j].starts_with(' ')
                        || lines[j].starts_with('\t')
                        || lines[j].trim().is_empty())
                {
                    body.push(lines[j]);
                    j += 1;
                }
                let text = format!("{}\n", body.join("\n").trim_end());
                let name = text
                    .strip_prefix("def ")
                    .and_then(|r| r.split('(').next())
                    .unwrap_or("?")
                    .to_string();
                let text = if text.contains("math.") {
                    format!("import math\n\n{text}")
                } else {
                    text
                };
                out.push((format!("demo/{name}"), text));
                i = j;
            } else {
                i += 1;
            }
        }
    }
    out
}

/// One generated witness kernel per math function the codegen lowers, so every
/// allowlist entry is exercised by a real compiled kernel.
pub fn math_witness_kernels() -> Vec<(String, String)> {
    pyths_codegen_wasm::emit::MATH_FUNCTIONS
        .iter()
        .map(|(name, arity)| {
            let args = if *arity == 1 { "x" } else { "x, 0.5" };
            (
                format!("witness/math_{name}"),
                format!(
                    "import math\n\ndef w_{name}(x: float) -> float:\n    return math.{name}({args}) + 0.0\n"
                ),
            )
        })
        .collect()
}

/// Every A9 corpus kernel module: livermore, the wasm_net corpus dump, the
/// demo notebook kernels, `examples/**` and the math witnesses. Only modules
/// that parse (negative fixtures / `.psc`-only syntax are skipped by the
/// existing examples gate the same way).
pub fn corpus() -> Vec<(String, String)> {
    let root = repo();
    let mut out = Vec::new();
    for (label, dir) in [
        ("livermore", "tests/differential/livermore"),
        ("wasm_net", "tests/differential/wasm_net/corpus_dump"),
        ("examples", "examples"),
    ] {
        let mut files = Vec::new();
        ps_files(&root.join(dir), &mut files);
        assert!(!files.is_empty(), "{label} corpus is empty");
        for f in files {
            let rel = f.strip_prefix(&root).unwrap().display().to_string();
            out.push((
                format!("{label}:{rel}"),
                std::fs::read_to_string(&f).unwrap(),
            ));
        }
    }
    out.extend(demo_kernels());
    out.extend(math_witness_kernels());
    out
}

/// Re-encode `wasm` with ONE extra function import `module.name` of type
/// `(i32, i32, i32, i32) -> i32` (WASI `fd_write`'s shape) appended after the
/// existing imports; every defined function index shifts by one. The result is
/// a VALID module (the caller asserts it): a real kernel that can reach a host.
pub fn inject_host_import(wasm: &[u8], module: &str, name: &str) -> Vec<u8> {
    inject(wasm, module, name, Injected::Func4)
}

/// As [`inject_host_import`] but with a different import shape.
pub enum Injected {
    /// `(i32 × 4) -> i32`
    Func4,
    /// `(i32) -> i32` — an allowlisted NAME with the wrong signature.
    FuncI32,
    /// `() -> f64` — an f64-returning arity-0 import (e.g. a clock / random).
    FuncF64Nullary,
    /// `(f64) -> f64` — the allowlist's unary `math.*` signature (#493b Mb1a: no compiled kernel
    /// imports `math` any more, so the allowlist controls run on injected modules).
    FuncF64Unary,
    /// `(f64, f64) -> f64` — the allowlist's binary `math.*` signature (`pow`, `atan2`).
    FuncF64Binary,
    /// an immutable `i32` global import (shifts global indices instead).
    GlobalI32,
}

pub fn inject(wasm: &[u8], module: &str, name: &str, shape: Injected) -> Vec<u8> {
    use wasmparser::{Parser, Payload, TypeRef};
    let mut n_func_imports = 0u32;
    let mut n_global_imports = 0u32;
    let mut n_types = 0u32;
    for p in Parser::new(0).parse_all(wasm) {
        match p.unwrap() {
            Payload::TypeSection(r) => n_types = r.count(),
            Payload::ImportSection(r) => {
                for i in r {
                    match i.unwrap().ty {
                        TypeRef::Func(_) => n_func_imports += 1,
                        TypeRef::Global(_) => n_global_imports += 1,
                        _ => {}
                    }
                }
            }
            _ => {}
        }
    }
    let mut r = Injector {
        module: module.to_string(),
        name: name.to_string(),
        shape,
        n_func_imports,
        n_global_imports,
        new_type: n_types,
        injected: false,
    };
    let mut out = wasm_encoder::Module::new();
    r.parse_core_module(&mut out, Parser::new(0), wasm)
        .expect("re-encode");
    assert!(r.injected, "injector found no place for the import section");
    out.finish()
}

struct Injector {
    module: String,
    name: String,
    shape: Injected,
    n_func_imports: u32,
    n_global_imports: u32,
    new_type: u32,
    injected: bool,
}

impl Injector {
    fn is_func(&self) -> bool {
        !matches!(self.shape, Injected::GlobalI32)
    }
    fn push(&mut self, imports: &mut ImportSection) {
        let ty = match self.shape {
            Injected::GlobalI32 => EntityType::Global(wasm_encoder::GlobalType {
                val_type: ValType::I32,
                mutable: false,
                shared: false,
            }),
            _ => EntityType::Function(self.new_type),
        };
        imports.import(&self.module, &self.name, ty);
        self.injected = true;
    }
}

impl Reencode for Injector {
    type Error = std::convert::Infallible;

    fn function_index(&mut self, f: u32) -> u32 {
        if self.is_func() && f >= self.n_func_imports {
            f + 1
        } else {
            f
        }
    }

    fn global_index(&mut self, g: u32) -> u32 {
        if !self.is_func() && g >= self.n_global_imports {
            g + 1
        } else {
            g
        }
    }

    fn parse_type_section(
        &mut self,
        types: &mut wasm_encoder::TypeSection,
        section: wasmparser::TypeSectionReader<'_>,
    ) -> Result<(), Error<Self::Error>> {
        utils::parse_type_section(self, types, section)?;
        match self.shape {
            Injected::Func4 => {
                types.ty().function([ValType::I32; 4], [ValType::I32]);
            }
            Injected::FuncI32 => {
                types.ty().function([ValType::I32], [ValType::I32]);
            }
            Injected::FuncF64Nullary => {
                types.ty().function([], [ValType::F64]);
            }
            Injected::FuncF64Unary => {
                types.ty().function([ValType::F64], [ValType::F64]);
            }
            Injected::FuncF64Binary => {
                types
                    .ty()
                    .function([ValType::F64, ValType::F64], [ValType::F64]);
            }
            Injected::GlobalI32 => {}
        }
        Ok(())
    }

    fn parse_import_section(
        &mut self,
        imports: &mut ImportSection,
        section: wasmparser::ImportSectionReader<'_>,
    ) -> Result<(), Error<Self::Error>> {
        utils::parse_import_section(self, imports, section)?;
        self.push(imports);
        Ok(())
    }

    fn intersperse_section_hook(
        &mut self,
        module: &mut wasm_encoder::Module,
        after: Option<SectionId>,
        before: Option<SectionId>,
    ) -> Result<(), Error<Self::Error>> {
        // The original has no import section: insert one right after the type section.
        if !self.injected && after == Some(SectionId::Type) && before != Some(SectionId::Import) {
            let mut imports = ImportSection::new();
            self.push(&mut imports);
            module.section(&imports);
        }
        Ok(())
    }
}

/// The module is valid WebAssembly (with the compiler's feature set).
pub fn is_valid(wasm: &[u8]) -> bool {
    wasmparser::Validator::new().validate_all(wasm).is_ok()
}
