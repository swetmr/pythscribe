//! Runs the handled-exception state test at the host stack limit (`runtime/src/exc_state.test.mjs`) under
//! `cargo test`, so it runs wherever the workspace tests run.
//!
//! The test drives the compiled handler bracket (the previous handled exception saved in a local of the handling
//! frame and written back by a store) through a recursion that ends in the engine's stack overflow inside handlers.
//! Its paired negative control (subtest 3: the same recursion with the restore made by a call must show levels that
//! see another level's exception as handled) is required here by name, so a run that stopped exercising the stack
//! limit cannot pass. Subtest 4 runs a program in a child process (a coroutine created inside an awaited call runs
//! at its own first send); subtest 6 drives a host-called coroutine function through its deferred twin; subtest 7
//! through every runtime call authority that calls a Python value; subtest 8 `asyncio.run` of a coroutine function
//! (the realm wrapper reaches the authority once); subtest 9 a routed call of a value that is not a function fails as
//! the raw call does (TypeError, never AttributeError).

use std::path::PathBuf;
use std::process::Command;

#[test]
fn exc_state_survives_the_host_stack_limit_with_its_control() {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let gate = root.join("runtime/src/exc_state.test.mjs");
    assert!(gate.is_file(), "missing {}", gate.display());
    let out = Command::new("node")
        .arg("--test")
        .arg("--test-reporter=tap")
        .arg(&gate)
        .current_dir(&root)
        .output()
        .expect("node must be on PATH to run the exception state test");
    let stdout = String::from_utf8_lossy(&out.stdout);
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(
        out.status.success(),
        "exception state test failed:\n{stdout}\n{stderr}"
    );
    for want in [
        "# tests 9",
        "# pass 9",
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
        "the restore-by-call control did not run:\n{stdout}"
    );
}
