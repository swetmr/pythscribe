//! #534 C1 (validation "licences" row, W-C7): `pyths licenses` prints the committed third-party
//! notices byte-for-byte, and they carry every line of the `pythscribe.notices` section text -- which
//! the `crm-notices` gate derives from the BLOB's own symbols (an unattributed symbol, NC-C3, is RED
//! there), so the CLI's expectation is the blob's, not `vendored.json`'s alone.

use std::path::PathBuf;
use std::process::Command;

fn repo() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn pyths_licenses() -> String {
    let out = Command::new(env!("CARGO_BIN_EXE_pyths"))
        .arg("licenses")
        .output()
        .expect("run pyths");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).expect("utf-8")
}

#[test]
fn licenses_prints_the_committed_notices_byte_exact() {
    let committed =
        std::fs::read_to_string(repo().join("third_party/THIRD_PARTY_NOTICES.md")).unwrap();
    assert_eq!(pyths_licenses(), committed);
}

#[test]
fn licenses_carries_every_core_math_and_musl_line_and_both_mit_texts() {
    let printed = pyths_licenses();
    let section = pyths_codegen_wasm::crm::EMBEDDED_NOTICES;
    let mut copyright: Vec<&str> = section
        .lines()
        .filter(|l| l.starts_with("Copyright"))
        .collect();
    copyright.sort();
    copyright.dedup(); // musl's line is also the first line of its MIT block
    assert_eq!(copyright.len(), 15, "14 CORE-MATH lines + musl's");
    for l in &copyright {
        assert!(printed.contains(l), "pyths licenses lacks {l:?}");
    }
    let cm = std::fs::read_to_string(repo().join("third_party/core-math/LICENSE")).unwrap();
    assert!(
        printed.contains(cm.trim_end()),
        "the CORE-MATH LICENSE text is not byte-exact in `pyths licenses`"
    );
    // NC-C3b at this surface: a notice with one copyright line removed no longer satisfies the check
    let edited = printed.replacen(copyright[0], "", usize::MAX);
    assert!(!copyright.iter().all(|l| edited.contains(l)));
}

/// MU2 2.3 (user decision 2026-10-22): the binary embeds the `ucd` blob unit, which links the prebuilt Rust `core`
/// and `compiler_builtins`, so `pyths licenses` carries their copyright line and both vendored licence texts
/// byte-exact (the expectation comes from the committed vendored copies, not from the printed text itself).
#[test]
fn licenses_carries_the_rust_core_and_compiler_builtins_notices() {
    let printed = pyths_licenses();
    let line = "Copyright: The Rust Project Developers (see https://thanks.rust-lang.org)";
    assert!(
        std::fs::read_to_string(repo().join("third_party/rust-core/COPYRIGHT-library.txt"))
            .unwrap()
            .lines()
            .any(|l| l == line),
        "the copyright line is sourced from the vendored excerpt"
    );
    assert_eq!(
        printed.matches(&format!("- {line}")).count(),
        2,
        "one per Rust component"
    );
    for f in [
        "third_party/rust-core/LICENSE-MIT",
        "third_party/rust-compiler-builtins/LICENSE.txt",
    ] {
        let t = std::fs::read_to_string(repo().join(f)).unwrap();
        assert!(
            printed.contains(t.trim_end()),
            "{f} is not byte-exact in `pyths licenses`"
        );
    }
    for n in ["905_rust-core.txt", "906_rust-compiler-builtins.txt"] {
        assert!(printed.contains(n), "`pyths licenses` lacks the notice {n}");
    }
}
