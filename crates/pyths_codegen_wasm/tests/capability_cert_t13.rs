//! T13 witness for the A9 capability certificate, written against the
//! PRE-EXISTING certificate API only (`build_certificate` + `check_certificate`)
//! so it compiles on the base commit: there, a real compiled kernel re-encoded
//! with a WASI host import is ACCEPTED (the checker read only the export
//! section) -> this test is RED; with point 4 it is rejected -> green.

#[path = "support/a9.rs"]
mod a9;

use pyths_codegen_wasm::cert::{build_certificate, check_certificate};
use pyths_codegen_wasm::codegen_wasm;

#[test]
fn t13_kernel_with_a_host_import_fails_the_admission_certificate() {
    let src = std::fs::read_to_string(
        a9::repo().join("tests/differential/livermore/k03_inner_product.ps"),
    )
    .expect("livermore k03");
    let module = pyths_parser::parse(&src).unwrap();
    let out = codegen_wasm(&module);
    assert!(!out.wasm.is_empty(), "k03 must compile to WASM");
    let cert = build_certificate(&module);
    assert!(
        check_certificate(&cert, &out.wasm, &module).is_empty(),
        "honest kernel certifies"
    );

    let bad = a9::inject_host_import(&out.wasm, "wasi_snapshot_preview1", "fd_write");
    assert!(a9::is_valid(&bad), "the injected kernel is a valid module");
    let v = check_certificate(&cert, &bad, &module);
    assert!(
        v.iter()
            .any(|m| m.contains("wasi_snapshot_preview1.fd_write")),
        "a kernel importing a WASI host function was ACCEPTED by the WASM certificate: {v:?}"
    );
}
