//! E2.1 (c): the engine driver writes EXACTLY the published bytes. `pyths compile --engine` writes a file; the same
//! source and spec through `pyths_codegen_wasm::codegen_engine` (the publish authority's `FinalModule` bytes) must be
//! byte-equal to it. The paired negative control (test-faults build): `engine_mutate_after_publish` appends a VALID
//! custom section after the gate, which `--check` accepts, and this comparison goes RED.

use std::path::Path;
use std::process::Command;

const KERNELS: &[(&str, &str)] = &[
    // a CRM kernel (a routine is linked) and a kernel that links nothing (the identity rule)
    (
        "import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n",
        "k:float",
    ),
    (
        "def k(x: float) -> float:\n    return x * 2.0 + 1.0\n",
        "k:float",
    ),
];

fn published(src: &str, spec: &str) -> Vec<u8> {
    let module = pyths_parser::parse(src).expect("parses");
    let helpers =
        pyths_parser::parse(&pyths_codegen_wasm::engine::helper_source()).expect("helpers parse");
    let spec = pyths_codegen_wasm::engine::EngineSpec::parse(spec).expect("spec");
    // the CLI's unit: its source's binding inventory (#634) is published with the module
    pyths_codegen_wasm::codegen_engine_with(
        &module,
        &helpers,
        &spec,
        &pyths_codegen_wasm::crm::Options::default(),
        Some(src),
    )
    .expect("compiles")
    .wasm
}

fn written(dir: &Path, src: &str, spec: &str, fault: Option<&str>) -> Vec<u8> {
    std::fs::write(dir.join("k.ps"), src).unwrap();
    let mut c = Command::new(env!("CARGO_BIN_EXE_pyths"));
    if let Some(f) = fault {
        c.args(["--test-fault", f]);
    }
    let out = c
        .arg("compile")
        .arg(dir.join("k.ps"))
        .args(["--target", "wasm", "--engine", spec, "--quiet", "-o"])
        .arg(dir.join("k.js"))
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    std::fs::read(dir.join("k.wasm")).unwrap()
}

fn tmp(tag: &str) -> std::path::PathBuf {
    let d = std::env::temp_dir().join(format!("e2pg-{}-{tag}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d
}

#[test]
fn test_e2_engine_driver_writes_the_published_bytes() {
    for (i, (src, spec)) in KERNELS.iter().enumerate() {
        let d = tmp(&format!("g{i}"));
        assert_eq!(
            written(&d, src, spec, None),
            published(src, spec),
            "kernel {i}: the written engine module is not the publish authority's bytes"
        );
    }
}

#[cfg(feature = "test-faults")]
#[test]
fn test_e2_engine_driver_control_mutate_after_publish_is_red() {
    for (i, (src, spec)) in KERNELS.iter().enumerate() {
        let d = tmp(&format!("r{i}"));
        assert_ne!(
            written(&d, src, spec, Some("engine_mutate_after_publish")),
            published(src, spec),
            "kernel {i}: a post-gate edit is invisible to the byte comparison (vacuous)"
        );
    }
}
