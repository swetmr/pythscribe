// The build-identity stamp (spec 25-09-26 unified-evidence-schema, req 4.1 item 1).
//
// Shared by `build.rs` (via `include!`) and `tests/build_info.rs` (via `#[path]`), so the
// function the tests exercise is the function the build runs. No dependencies: `git` is
// spawned with `std::process::Command`, so Cargo.lock, the third-party licence inventory and
// the offline `cargo fetch` closure are unchanged. It NEVER fails a build: any git problem
// yields `commit = "unknown"`.
//
// * commit = the 40-hex HEAD, ONLY IF `git rev-parse --show-toplevel` equals the canonicalised
//   workspace root AND `git ls-files --error-unmatch Cargo.toml` succeeds there (a source ZIP
//   unpacked inside another repository never stamps that repository's HEAD);
// * dirty  = `git status --porcelain --untracked-files=all -- crates runtime .cargo Cargo.toml
//   Cargo.lock` is non-empty (an untracked `crates/<x>/build.rs` or `.cargo/config.toml`
//   changes the build, so it makes the stamp dirty);
// * rerun  = the paths whose change must re-run the build script: HEAD, the loose-ref
//   directory and the ref HEAD resolves to, packed-refs (git paths via `--git-path`, so
//   worktrees work), Cargo.toml, Cargo.lock, crates/, runtime/, .cargo/ (existing paths only).

#[allow(dead_code)]
pub struct Stamp {
    pub commit: String,
    pub dirty: bool,
    pub rerun: Vec<std::path::PathBuf>,
}

const GIT_REDIRECT_VARS: [&str; 8] = [
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
];

fn stamp_git(root: &std::path::Path, args: &[&str]) -> Option<String> {
    let mut cmd = std::process::Command::new("git");
    cmd.args(args).current_dir(root);
    for v in GIT_REDIRECT_VARS {
        cmd.env_remove(v);
    }
    let out = cmd.output().ok()?;
    if !out.status.success() {
        return None;
    }
    Some(
        String::from_utf8_lossy(&out.stdout)
            .trim_end_matches(['\n', '\r'])
            .to_string(),
    )
}

#[allow(dead_code)]
pub fn stamp(workspace_root: &std::path::Path) -> Stamp {
    let unknown = || Stamp {
        commit: "unknown".to_string(),
        dirty: false,
        rerun: Vec::new(),
    };
    let root = match std::fs::canonicalize(workspace_root) {
        Ok(p) => p,
        Err(_) => return unknown(),
    };
    let top = match stamp_git(&root, &["rev-parse", "--show-toplevel"]) {
        Some(t) => t,
        None => return unknown(),
    };
    match std::fs::canonicalize(&top) {
        Ok(t) if t == root => {}
        _ => return unknown(),
    }
    if stamp_git(&root, &["ls-files", "--error-unmatch", "Cargo.toml"]).is_none() {
        return unknown();
    }
    let commit = match stamp_git(&root, &["rev-parse", "HEAD"]) {
        Some(c) if c.len() == 40 && c.bytes().all(|b| b.is_ascii_hexdigit()) => {
            c.to_ascii_lowercase()
        }
        _ => return unknown(),
    };
    let dirty = match stamp_git(
        &root,
        &[
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--",
            "crates",
            "runtime",
            ".cargo",
            "Cargo.toml",
            "Cargo.lock",
        ],
    ) {
        Some(s) => !s.trim().is_empty(),
        None => true, // cannot tell: never claim clean
    };
    let mut rerun = Vec::new();
    let git_path = |p: &str| -> Option<std::path::PathBuf> {
        let s = stamp_git(&root, &["rev-parse", "--git-path", p])?;
        let pb = std::path::PathBuf::from(s);
        Some(if pb.is_absolute() { pb } else { root.join(pb) })
    };
    let mut candidates = vec![
        git_path("HEAD"),
        git_path("packed-refs"),
        git_path("refs/heads"),
    ];
    if let Some(r) = stamp_git(&root, &["symbolic-ref", "-q", "HEAD"]) {
        candidates.push(git_path(&r));
    }
    for rel in ["Cargo.toml", "Cargo.lock", "crates", "runtime", ".cargo"] {
        candidates.push(Some(root.join(rel)));
    }
    for p in candidates.into_iter().flatten() {
        if p.exists() {
            rerun.push(p);
        }
    }
    Stamp {
        commit,
        dirty,
        rerun,
    }
}
