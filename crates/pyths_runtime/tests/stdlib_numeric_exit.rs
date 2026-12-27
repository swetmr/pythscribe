//! Runs the stdlib numeric exit gate (`runtime/src/stdlib/numeric_exit.test.mjs`) under `cargo test`, so the
//! gate runs wherever the workspace tests run.
//!
//! The gate introspects every runtime stdlib module file and every export, calls each module function and each
//! constructed instance's method positionally at arity 0..2 (static methods 0..1) with a catalogue of Python
//! values, and fails when a value reaching Python is representation-invalid (an unboxed `-0`, or a BigInt in the
//! safe-integer range). It does not reach a member that needs more required arguments than that arity (`re.subn`),
//! keyword arguments, or the methods of an object a function returns (`re.Match`); the gate file lists the uncovered
//! shapes. Its paired negative control (a planted raw exit of each shape must
//! be flagged by the same walk) is subtest 3 of the same file; this wrapper requires all three subtests to pass and
//! none to be skipped, so a gate that stopped running its control cannot pass here.

use std::path::PathBuf;
use std::process::Command;

#[test]
fn stdlib_numeric_exit_gate_passes_with_its_control() {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let gate = root.join("runtime/src/stdlib/numeric_exit.test.mjs");
    assert!(gate.is_file(), "missing {}", gate.display());
    let out = Command::new("node")
        .arg("--test")
        .arg("--test-reporter=tap")
        .arg(&gate)
        .current_dir(&root)
        .output()
        .expect("node must be on PATH to run the stdlib numeric exit gate");
    let stdout = String::from_utf8_lossy(&out.stdout);
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(
        out.status.success(),
        "numeric exit gate failed:\n{stdout}\n{stderr}"
    );
    for want in [
        "# tests 3",
        "# pass 3",
        "# fail 0",
        "# skipped 0",
        "# todo 0",
    ] {
        assert!(
            stdout.lines().any(|l| l.trim() == want),
            "expected `{want}` in:\n{stdout}"
        );
    }
    assert!(
        stdout.contains("ok 3 - negative control"),
        "the planted-exit control did not run:\n{stdout}"
    );
}
