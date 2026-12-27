//! #588 end to end: a module's imported names are attributes of the module, so a chain of relative
//! `from .x import NAME` re-exports links in the bundle exactly as CPython's `_PyEval_ImportFrom`
//! reads them from the intermediate module's `__dict__`. Expected outputs are CPython 3.14's
//! (`python -E -s -m pkg.<entry>`); the paired fault control lives in the emitter crate
//! (`control_n588_no_import_reexport_is_red`).

use std::path::Path;
use std::process::Command;

fn node_present() -> bool {
    Command::new("node")
        .arg("--version")
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
}

fn bundle_and_run(tag: &str, files: &[(&str, &str)], entry: &str) -> (bool, String, String) {
    let root = std::env::temp_dir().join(format!(
        "pyths_import_reexport_588_{}_{tag}",
        std::process::id()
    ));
    let _ = std::fs::remove_dir_all(&root);
    for (rel, src) in files {
        let p = root.join(rel);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(&p, src).unwrap();
    }
    let out = root.join("_bundle.mjs");
    let b = Command::new(env!("CARGO_BIN_EXE_pyths"))
        .current_dir(&root)
        .args(["bundle", entry, "-o"])
        .arg(&out)
        .output()
        .unwrap();
    assert!(
        b.status.success(),
        "{tag}: bundle failed: {}",
        String::from_utf8_lossy(&b.stderr)
    );
    let r = Command::new("node").arg(Path::new(&out)).output().unwrap();
    let _ = std::fs::remove_dir_all(&root);
    (
        r.status.success(),
        String::from_utf8_lossy(&r.stdout).trim_end().to_string(),
        String::from_utf8_lossy(&r.stderr).to_string(),
    )
}

/// (tag, package files, entry, CPython's stdout)
type Case<'a> = (&'a str, &'a [(&'a str, &'a str)], &'a str, &'a str);

#[test]
fn spots_588_bundle_chains_link_like_cpython() {
    if !node_present() {
        panic!("node must be on PATH for the #588 bundle SPOTs");
    }
    let cases: &[Case] = &[
        (
            "issue_chain",
            &[
                ("pkg/__init__.py", ""),
                ("pkg/mm.py", "TABLE = [1, 2]\n"),
                ("pkg/n.py", "from .mm import TABLE\n"),
                ("pkg/p.py", "from .n import TABLE\nprint(TABLE)\n"),
            ],
            "pkg/p.py",
            "[1, 2]",
        ),
        (
            "alias_chain",
            &[
                ("pkg/__init__.py", ""),
                ("pkg/mm.py", "def f():\n    return 7\n"),
                ("pkg/n.py", "from .mm import f as g\n"),
                ("pkg/p.py", "from .n import g\nprint(g())\n"),
            ],
            "pkg/p.py",
            "7",
        ),
        (
            "depth4",
            &[
                ("pkg/__init__.py", ""),
                ("pkg/a.py", "V = 'deep'\n"),
                ("pkg/b.py", "from .a import V\n"),
                ("pkg/c.py", "from .b import V\n"),
                ("pkg/d.py", "from .c import V\nprint(V)\n"),
            ],
            "pkg/d.py",
            "deep",
        ),
        (
            "star_of_reexport",
            &[
                ("pkg/__init__.py", ""),
                ("pkg/mm.py", "Q = 3\n"),
                ("pkg/n.py", "from .mm import Q\nH = 4\n"),
                ("pkg/p.py", "from .n import *\nprint(Q + H)\n"),
            ],
            "pkg/p.py",
            "7",
        ),
        (
            "try_import_fallback_kept",
            &[
                ("pkg/__init__.py", ""),
                ("pkg/mm.py", "V = 5\n"),
                (
                    "pkg/n.py",
                    "try:\n    from .mm import V\nexcept ImportError:\n    V = 0\n",
                ),
                ("pkg/p.py", "from .n import V\nprint(V)\n"),
            ],
            "pkg/p.py",
            "5",
        ),
    ];
    for (tag, files, entry, want) in cases {
        let (ok, out, err) = bundle_and_run(tag, files, entry);
        assert!(
            ok && out == *want,
            "{tag}: want {want:?}, got {out:?} (ok={ok})\n{err}"
        );
    }
}
