//! E2.1: `codegen_engine` publishes EVERY engine module through `crm::publish` with the driver's options. GREEN: a
//! module the gate must reject (`Mutant::OmitNotices`) is an `EngineRefusal` naming the publish gate. Paired negative
//! control (test-faults): `publish_skips_verify` makes the same compile succeed.

use pyths_codegen_wasm::crm::{Mutant, Options};
use pyths_codegen_wasm::engine::{self, EngineSpec};

const EXP: &str = "import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n";

fn compile(src: &str, spec: &str, opts: &Options) -> Result<Vec<u8>, engine::EngineRefusal> {
    let module = pyths_parser::parse(src).expect("parse");
    let helpers = pyths_parser::parse(&engine::helper_source()).expect("helpers parse");
    let spec = EngineSpec::parse(spec).expect("spec");
    pyths_codegen_wasm::codegen_engine_with(&module, &helpers, &spec, opts, None).map(|o| o.wasm)
}

fn omit() -> Options {
    Options {
        mutant: Some(Mutant::OmitNotices),
        ..Default::default()
    }
}

#[test]
fn test_e2_codegen_engine_refuses_what_the_publish_gate_rejects() {
    let e = compile(EXP, "k:float", &omit()).expect_err("the gate rejects the omit-notices module");
    assert_eq!(e.reason, engine::R_NOT_COMPILABLE);
    assert!(
        e.message.contains("publish gate") && e.message.contains("(c)"),
        "{}",
        e.message
    );
    // the default options publish it
    let ok = compile(EXP, "k:float", &Options::default()).expect("publishes");
    assert!(pyths_codegen_wasm::crm::verify_final(&ok).is_ok());
}

#[test]
fn test_e2_codegen_engine_publish_is_identity_without_placeholders() {
    // a kernel that links nothing: publish returns its bytes unchanged and they verify
    let src = "def k(x: float) -> float:\n    return x * 2.0 + 1.0\n";
    let w = compile(src, "k:float", &Options::default()).expect("compiles");
    let again = pyths_codegen_wasm::crm::publish(
        &w,
        pyths_codegen_wasm::crm::Blob::embedded(),
        &Options::default(),
    )
    .expect("re-publish");
    assert_eq!(again.bytes(), w.as_slice());
}

#[cfg(feature = "test-faults")]
#[test]
fn test_e2_codegen_engine_control_publish_skips_verify_is_red() {
    pyths_codegen_wasm::test_faults::set_thread(Some("publish_skips_verify"));
    let r = compile(EXP, "k:float", &omit());
    pyths_codegen_wasm::test_faults::set_thread(None);
    assert!(
        r.is_ok(),
        "with the gate skipped the omit-notices module must be published (the GREEN test sees the gate)"
    );
}
