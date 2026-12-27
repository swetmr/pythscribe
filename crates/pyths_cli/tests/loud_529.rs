//! #529 — the JS-backend loud-crash cluster, pinned through the SHIPPED `pyths` binary.
//!
//! Each `tests/differential/loud_529/cases/<name>.ps` is a plain-Python program CPython 3.14
//! runs; `<name>.expected` is CPython 3.14.7's stdout (the 3-way harness
//! `tests/differential/loud_529/run.py` re-derives it from the live oracle). Here every case
//! runs on BOTH shipped JS paths and must print exactly that:
//!
//! * `pyths run` — the self-contained INLINE runtime (hand mirrors + the #170 extractor);
//! * `pyths compile --target js` + node — the PACKAGE runtime (`runtime/src/index.js`).
//!
//! The two paths carry separate runtime copies (e.g. the hand-inlined `__pyIsInstance`), so
//! both are pinned.
//!
//! Plus the item-1 compiler contract: `from __future__ import …` emits NO import (JS and
//! js+wasm, where the annotated kernels must still be admitted), and CPython's refusals
//! (unknown feature, `braces`, not at the beginning of the file) are compile errors with
//! CPython's message.
//!
//! Paired negative control: at the base commit e8708636 every case crashed on both paths
//! and every refusal compiled cleanly — `tests/differential/loud_529/evidence/` records the
//! base run and the per-item mutation drills that turn these tests RED.

use std::path::{Path, PathBuf};
use std::process::Command;

fn pyths_bin() -> Command {
    Command::new(env!("CARGO_BIN_EXE_pyths"))
}

fn node_present() -> bool {
    Command::new("node")
        .arg("--version")
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
}

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .canonicalize()
        .unwrap()
}

fn cases_dir() -> PathBuf {
    repo_root()
        .join("tests")
        .join("differential")
        .join("loud_529")
        .join("cases")
}

fn file_url(p: &Path) -> String {
    format!(
        "file:///{}",
        p.to_string_lossy()
            .trim_start_matches("\\\\?\\")
            .replace('\\', "/")
    )
}

/// Rewire `pyths-runtime[/sub/path]` specifiers to the repo runtime source.
fn rewire(p: &Path) {
    let rt = repo_root().join("runtime").join("src");
    let src = std::fs::read_to_string(p).unwrap();
    let mut out = String::with_capacity(src.len());
    for line in src.lines() {
        let mut l = line.to_string();
        if let Some(start) = l.find("\"pyths-runtime/") {
            let rest = &l[start + 1..];
            let end = rest.find('"').unwrap();
            let spec = rest[..end].to_string();
            let sub = &spec["pyths-runtime/".len()..];
            let target = rt.join(format!("{sub}.js"));
            l = l.replace(
                &format!("\"{spec}\""),
                &format!("\"{}\"", file_url(&target)),
            );
        }
        l = l.replace(
            "\"pyths-runtime\"",
            &format!("\"{}\"", file_url(&rt.join("index.js"))),
        );
        out.push_str(&l);
        out.push('\n');
    }
    std::fs::write(p, out).unwrap();
}

fn cases() -> Vec<(String, PathBuf, String)> {
    let mut v: Vec<_> = std::fs::read_dir(cases_dir())
        .unwrap()
        .filter_map(|e| {
            let p = e.ok()?.path();
            (p.extension()? == "ps").then_some(p)
        })
        .map(|p| {
            let stem = p.file_stem().unwrap().to_string_lossy().to_string();
            let exp = std::fs::read_to_string(p.with_extension("expected"))
                .unwrap_or_else(|_| panic!("missing {stem}.expected"))
                .replace("\r\n", "\n");
            (stem, p, exp)
        })
        .collect();
    v.sort();
    assert_eq!(v.len(), 5, "one case per #529 item");
    v
}

/// A case whose program reads a standard-library name that is OFF the inclusion table (it has a measured cell
/// where it differs from CPython): the program is refused with that name's key, at compile time, instead of
/// running. `(stem, key)`. Every other case must print CPython's output.
const REFUSED_CASES: &[(&str, &str)] = &[("03_filter_none", "LINC:A:itertools.groupby")];

fn refused_key(stem: &str) -> Option<&'static str> {
    REFUSED_CASES
        .iter()
        .find(|(s, _)| *s == stem)
        .map(|(_, k)| *k)
}

/// Is `stderr` the refusal with `key` (the key opens an `error:` line)?
fn is_refusal(stderr: &str, key: &str) -> bool {
    stderr.lines().any(|l| {
        l.trim_start()
            .strip_prefix("error: ")
            .is_some_and(|m| m.starts_with(key))
    })
}

#[test]
fn loud_529_inline_run_matches_cpython() {
    if !node_present() {
        eprintln!("skipping: node not found");
        return;
    }
    let mut bad = Vec::new();
    for (stem, path, expected) in cases() {
        let out = pyths_bin()
            .args(["run", "--quiet"])
            .arg(&path)
            .output()
            .unwrap();
        let stdout = String::from_utf8_lossy(&out.stdout).replace("\r\n", "\n");
        if let Some(key) = refused_key(&stem) {
            let err = String::from_utf8_lossy(&out.stderr);
            if out.status.success() || !is_refusal(&err, key) {
                bad.push(format!(
                    "{stem}: must be refused with `{key}`, got rc={:?}",
                    out.status.code()
                ));
            }
            continue;
        }
        if !out.status.success() || stdout != expected {
            bad.push(format!(
                "{stem}: rc={:?}\n--- stderr tail ---\n{}\n--- first differing line ---\n{}",
                out.status.code(),
                String::from_utf8_lossy(&out.stderr)
                    .lines()
                    .rev()
                    .take(6)
                    .collect::<Vec<_>>()
                    .join("\n"),
                first_diff(&expected, &stdout)
            ));
        }
    }
    assert!(
        bad.is_empty(),
        "`pyths run` diverges from CPython 3.14:\n{}",
        bad.join("\n\n")
    );
}

#[test]
fn loud_529_package_runtime_matches_cpython() {
    if !node_present() {
        eprintln!("skipping: node not found");
        return;
    }
    let tmp = tempfile::tempdir().unwrap();
    let mut bad = Vec::new();
    for (stem, path, expected) in cases() {
        let js = tmp.path().join(format!("{stem}.mjs"));
        let c = pyths_bin()
            .args(["compile", "--quiet", "--no-dts", "--target", "js"])
            .arg(&path)
            .arg("-o")
            .arg(&js)
            .output()
            .unwrap();
        if let Some(key) = refused_key(&stem) {
            let err = String::from_utf8_lossy(&c.stderr);
            if c.status.success() || !is_refusal(&err, key) {
                bad.push(format!(
                    "{stem}: must be refused with `{key}` at compile time"
                ));
            }
            continue;
        }
        assert!(
            c.status.success(),
            "{stem}: compile failed: {}",
            String::from_utf8_lossy(&c.stderr)
        );
        rewire(&js);
        let out = Command::new("node").arg(&js).output().unwrap();
        let stdout = String::from_utf8_lossy(&out.stdout).replace("\r\n", "\n");
        if !out.status.success() || stdout != expected {
            bad.push(format!(
                "{stem}: rc={:?} {}\n{}",
                out.status.code(),
                String::from_utf8_lossy(&out.stderr)
                    .lines()
                    .take(4)
                    .collect::<Vec<_>>()
                    .join(" | "),
                first_diff(&expected, &stdout)
            ));
        }
    }
    assert!(
        bad.is_empty(),
        "package-runtime path diverges from CPython 3.14:\n{}",
        bad.join("\n\n")
    );
}

fn first_diff(want: &str, got: &str) -> String {
    for (i, (w, g)) in want.lines().zip(got.lines()).enumerate() {
        if w != g {
            return format!("line {}: want {w:?}\n         got  {g:?}", i + 1);
        }
    }
    format!(
        "line counts differ: want {} got {}",
        want.lines().count(),
        got.lines().count()
    )
}

const FUTURE_SRC: &str = "\"\"\"doc\"\"\"\nfrom __future__ import annotations\nfrom __future__ import (division,)\n\n\ndef add(a: int, b: int) -> int:\n    return a + b\n\n\nprint(add(1, 2))\n";

#[test]
fn future_directive_emits_no_import_on_js_or_js_wasm() {
    let tmp = tempfile::tempdir().unwrap();
    let src = tmp.path().join("fut.ps");
    std::fs::write(&src, FUTURE_SRC).unwrap();
    for target in ["js", "js+wasm"] {
        let js = tmp
            .path()
            .join(format!("fut_{}.js", target.replace('+', "_")));
        let out = pyths_bin()
            .args(["compile", "--no-dts", "--verbose", "--target", target])
            .arg(&src)
            .arg("-o")
            .arg(&js)
            .env("PYTHS_NO_CACHE", "1")
            .output()
            .unwrap();
        let log = format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(out.status.success(), "{target}: {log}");
        let text = std::fs::read_to_string(&js).unwrap();
        for bad in ["__future__", "--future--", "annotations", "division"] {
            assert!(
                !text.contains(bad),
                "{target}: emitted JS mentions {bad:?}:\n{text}"
            );
        }
        if target == "js+wasm" {
            assert!(
                log.contains("WASM: add"),
                "js+wasm must still admit the annotated kernel: {log}"
            );
        }
    }
}

#[test]
fn future_directive_refusals_match_cpython_messages() {
    let tmp = tempfile::tempdir().unwrap();
    for (i, (src, msg)) in [
        (
            "from __future__ import nope\nprint(1)\n",
            "future feature nope is not defined",
        ),
        ("from __future__ import braces\n", "not a chance"),
        (
            "print(1)\nfrom __future__ import annotations\n",
            "from __future__ imports must occur at the beginning of the file",
        ),
        (
            "def f():\n    from __future__ import annotations\n",
            "from __future__ imports must occur at the beginning of the file",
        ),
    ]
    .iter()
    .enumerate()
    {
        let p = tmp.path().join(format!("r{i}.ps"));
        std::fs::write(&p, src).unwrap();
        let out = pyths_bin()
            .args(["compile", "--no-dts"])
            .arg(&p)
            .arg("-o")
            .arg(tmp.path().join(format!("r{i}.js")))
            .output()
            .unwrap();
        let log = format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(
            !out.status.success(),
            "{src:?} must be refused (CPython: SyntaxError: {msg})"
        );
        assert!(log.contains(msg), "{src:?}: want {msg:?} in:\n{log}");
    }
}

/// Review r1 B1 (SILENT-corruption arm): a predicate that reads as a MISSING value (today:
/// an unbound builtin-type method such as `str.isdigit`, which the runtime cannot yet
/// resolve) must NEVER be treated as `None` (the identity filter) — that printed
/// `['1', 'a']` where CPython prints `['1']`. Contract: print CPython's value, or fail
/// LOUD without printing a wrong one. Both JS paths; `filter` and `itertools.filterfalse`.
#[test]
fn filter_missing_predicate_is_never_the_identity_filter() {
    if !node_present() {
        eprintln!("skipping: node not found");
        return;
    }
    let tmp = tempfile::tempdir().unwrap();
    for (i, (src, cpython)) in [
        ("print(list(filter(str.isdigit, ['1', 'a'])))\n", "['1']\n"),
        ("print(list(filter(str.strip, [' ', 'a'])))\n", "['a']\n"),
        (
            "import itertools\nprint(list(itertools.filterfalse(str.isdigit, ['1', 'a'])))\n",
            "['a']\n",
        ),
    ]
    .iter()
    .enumerate()
    {
        let p = tmp.path().join(format!("b1_{i}.ps"));
        std::fs::write(&p, src).unwrap();
        let out = pyths_bin()
            .args(["run", "--quiet"])
            .arg(&p)
            .output()
            .unwrap();
        let stdout = String::from_utf8_lossy(&out.stdout).replace("\r\n", "\n");
        let ok = (out.status.success() && stdout == *cpython)
            || (!out.status.success() && stdout.is_empty());
        assert!(
            ok,
            "{src:?}: printed {stdout:?} (rc={:?}); CPython prints {cpython:?} — a wrong value is a silent-corruption regression",
            out.status.code()
        );
    }
}
