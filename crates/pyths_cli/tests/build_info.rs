//! The build-identity stamp (spec 25-09-26 unified-evidence-schema, req 4.1; validation C18 cargo).
//!
//! * `pyths build-info` prints exactly one canonical JSON line with the five keys, and its
//!   `commit` is this checkout's HEAD;
//! * `pyths --version` is byte-identical to before (its consumers parse it);
//! * the stamp FUNCTION the build script runs (`build_stamp.rs`, shared via `#[path]`) reports
//!   `dirty` exactly when a tracked file under `crates/` differs or an untracked file appears
//!   under `crates/` or `.cargo/` (N-3), and `unknown` without `.git` or when the workspace sits
//!   inside an unrelated repository (N-2).

#[path = "../build_stamp.rs"]
mod build_stamp;

use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};

fn pyths() -> Command {
    Command::new(env!("CARGO_BIN_EXE_pyths"))
}

fn workspace_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
}

/// git for FIXTURE SETUP only, under an isolated configuration (no user identity, signing,
/// hooks or autocrlf from the caller's global/system config can change the outcome).
fn git(dir: &Path, args: &[&str]) {
    let empty = std::env::temp_dir().join("pyths-build-info-empty.gitconfig");
    std::fs::write(&empty, "").unwrap();
    let hooks = std::env::temp_dir().join("pyths-build-info-no-hooks");
    std::fs::create_dir_all(&hooks).unwrap();
    let hooks_cfg = format!("core.hooksPath={}", hooks.display());
    let out = Command::new("git")
        .args([
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            "-c",
            &hooks_cfg,
            "-c",
            "init.defaultBranch=main",
        ])
        .args(args)
        .current_dir(dir)
        .env("GIT_CONFIG_GLOBAL", &empty)
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env_remove("GIT_DIR")
        .env_remove("GIT_WORK_TREE")
        .env_remove("GIT_INDEX_FILE")
        .output()
        .expect("git runs");
    assert!(
        out.status.success(),
        "git {args:?} failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

static N: AtomicUsize = AtomicUsize::new(0);

fn tempdir(tag: &str) -> PathBuf {
    let d = std::env::temp_dir().join(format!(
        "pyths-build-info-{}-{}-{}",
        std::process::id(),
        tag,
        N.fetch_add(1, Ordering::SeqCst)
    ));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d
}

/// A minimal workspace repo: Cargo.toml, Cargo.lock, crates/a/src/lib.rs, docs/x.md, committed.
fn workspace_repo(tag: &str) -> PathBuf {
    let d = tempdir(tag);
    std::fs::write(d.join("Cargo.toml"), "[workspace]\nmembers = []\n").unwrap();
    std::fs::write(d.join("Cargo.lock"), "version = 3\n").unwrap();
    std::fs::create_dir_all(d.join("crates/a/src")).unwrap();
    std::fs::write(d.join("crates/a/src/lib.rs"), "pub fn f() {}\n").unwrap();
    std::fs::create_dir_all(d.join("docs")).unwrap();
    std::fs::write(d.join("docs/x.md"), "x\n").unwrap();
    git(&d, &["init", "-q"]);
    git(&d, &["add", "-A"]);
    git(&d, &["commit", "-q", "-m", "init"]);
    d
}

#[test]
fn build_info_is_one_canonical_line_with_the_five_keys() {
    let out = pyths().arg("build-info").output().unwrap();
    assert!(out.status.success());
    let text = String::from_utf8(out.stdout).unwrap();
    let lines: Vec<&str> = text.lines().collect();
    assert_eq!(lines.len(), 1, "exactly one line: {text:?}");
    let v: serde_json::Value = serde_json::from_str(lines[0]).unwrap();
    let obj = v.as_object().unwrap();
    let keys: Vec<&String> = obj.keys().collect();
    assert_eq!(keys, ["commit", "dirty", "name", "schema", "version"]);
    assert_eq!(obj["name"], "pythscribe");
    assert_eq!(obj["schema"], 1);
    assert_eq!(obj["version"], env!("CARGO_PKG_VERSION"));
    assert!(obj["dirty"].is_boolean());
    // canonical: the same bytes as a sorted-keys, no-whitespace serialisation
    let canon = format!(
        "{{\"commit\":{},\"dirty\":{},\"name\":\"pythscribe\",\"schema\":1,\"version\":{}}}",
        obj["commit"], obj["dirty"], obj["version"]
    );
    assert_eq!(lines[0], canon);
}

#[test]
fn build_info_commit_is_this_checkouts_head() {
    let out = pyths().arg("build-info").output().unwrap();
    let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    let head = Command::new("git")
        .args(["rev-parse", "HEAD"])
        .current_dir(workspace_root())
        .output()
        .unwrap();
    if !head.status.success() {
        // built from a source archive: the stamp must say so
        assert_eq!(v["commit"], "unknown");
        return;
    }
    let head = String::from_utf8(head.stdout).unwrap().trim().to_string();
    assert_eq!(v["commit"], head.as_str());
}

#[test]
fn build_info_is_hidden_from_help() {
    let out = pyths().arg("--help").output().unwrap();
    let text = String::from_utf8_lossy(&out.stdout);
    assert!(
        !text.contains("build-info"),
        "build-info must be hidden: {text}"
    );
}

#[test]
fn version_output_is_unchanged() {
    let out = pyths().arg("--version").output().unwrap();
    assert!(out.status.success());
    assert_eq!(
        String::from_utf8(out.stdout).unwrap(),
        format!("pyths {}\n", env!("CARGO_PKG_VERSION"))
    );
}

#[test]
fn stamp_clean_repo_reports_head_and_not_dirty() {
    let d = workspace_repo("clean");
    let s = build_stamp::stamp(&d);
    assert_eq!(s.commit.len(), 40, "commit {:?}", s.commit);
    assert!(!s.dirty);
    assert!(!s.rerun.is_empty());
}

#[test]
fn stamp_dirty_when_a_tracked_crates_file_differs() {
    let d = workspace_repo("tracked");
    std::fs::write(d.join("crates/a/src/lib.rs"), "pub fn g() {}\n").unwrap();
    assert!(build_stamp::stamp(&d).dirty);
}

#[test]
fn stamp_dirty_when_an_untracked_build_rs_appears_under_crates() {
    let d = workspace_repo("untracked-crates");
    std::fs::write(d.join("crates/a/build.rs"), "fn main() {}\n").unwrap();
    assert!(
        build_stamp::stamp(&d).dirty,
        "N-3: an untracked build.rs changes the build"
    );
}

#[test]
fn stamp_dirty_when_an_untracked_cargo_config_appears() {
    let d = workspace_repo("untracked-cargo");
    std::fs::create_dir_all(d.join(".cargo")).unwrap();
    std::fs::write(d.join(".cargo/config.toml"), "[build]\nrustflags = []\n").unwrap();
    assert!(
        build_stamp::stamp(&d).dirty,
        "N-3: an untracked .cargo/config.toml changes the build"
    );
}

#[test]
fn stamp_not_dirty_for_changes_outside_the_build_inputs() {
    let d = workspace_repo("outside");
    std::fs::write(d.join("docs/x.md"), "changed\n").unwrap();
    std::fs::write(d.join("docs/new.md"), "new\n").unwrap();
    assert!(!build_stamp::stamp(&d).dirty);
}

#[test]
fn stamp_unknown_without_git() {
    let d = tempdir("nogit");
    std::fs::write(d.join("Cargo.toml"), "[workspace]\n").unwrap();
    let s = build_stamp::stamp(&d);
    // a temp dir may itself sit inside some repository; either way it is not the workspace root
    assert_eq!(s.commit, "unknown");
}

#[test]
fn stamp_unknown_when_the_workspace_sits_inside_an_unrelated_repo() {
    let outer = workspace_repo("outer");
    let ws = outer.join("vendor").join("ws");
    std::fs::create_dir_all(ws.join("crates")).unwrap();
    std::fs::write(ws.join("Cargo.toml"), "[workspace]\n").unwrap();
    // N-2: untracked inside the outer repo ...
    assert_eq!(build_stamp::stamp(&ws).commit, "unknown");
    // ... and even when the outer repo tracks it, the toplevel is not the workspace root
    git(&outer, &["add", "-A"]);
    git(&outer, &["commit", "-q", "-m", "vendor"]);
    assert_eq!(build_stamp::stamp(&ws).commit, "unknown");
}
