//! 609c r1 B1 / S9 — pins of the builtin-subclass authorities that two places must agree on.
//!
//! 1. THE shield census (runtime.js `__pySubJsNamesOf`): every function-valued, non-dunder JS name
//!    on a structural representation's prototype chain (Array / PyDict / PySet / PyFrozenSet /
//!    PyBytes / PyByteArray / PyComplex) is shielded at class creation — the runtime's own storage
//!    code reaches the BASE method under that name, every Python-level call the Python method. The
//!    codegen keeps a raw `this.m(…)` for a `self.m(…)` call only when `m` is NOT such a name on a
//!    class that may be a builtin subclass, so its copy (`emit::JS_SHIELD_NAMES`) must cover the
//!    runtime's census: a JS method added to a representation (or a new engine method on
//!    `Array.prototype`) that the codegen list lacks would silently route a user method of that
//!    name to the JS one — RED here.
//! 2. THE static primitive names (runtime.js `__pySubPrimNames`): the str / int / float type
//!    objects install their unbound builtin methods at load from a STATIC list (the box protocol
//!    cannot be built at load); it must equal the box prototype's own protocol names.
//!
//! Paired controls: the census check runs against a planted name (`__pySubJsNamesOf` answering an
//! extra name must be RED), so the comparison is not vacuous. Skips when node is unavailable.

use std::collections::BTreeSet;
use std::path::PathBuf;
use std::process::Command;

fn runtime_index() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../runtime/src/index.js")
}

fn node_available() -> bool {
    Command::new("node")
        .arg("--version")
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
}

fn node_json(script: &str) -> String {
    let p = runtime_index()
        .canonicalize()
        .unwrap()
        .display()
        .to_string();
    // (a Windows canonical path carries the verbatim prefix)
    let p = p.strip_prefix(r"\\?\").unwrap_or(&p).replace('\\', "/");
    let url = format!("file:///{}", p.trim_start_matches('/'));
    let src = script.replace("__RT__", &url);
    let out = Command::new("node")
        .args(["--input-type=module", "-e", &src])
        .output()
        .expect("node runs");
    assert!(
        out.status.success(),
        "node failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).unwrap().trim().to_string()
}

fn parse_list(s: &str) -> BTreeSet<String> {
    s.trim_matches(|c| c == '[' || c == ']')
        .split(',')
        .map(|x| x.trim().trim_matches('"').to_string())
        .filter(|x| !x.is_empty())
        .collect()
}

const CENSUS_JS: &str = r#"
import * as R from "__RT__";
const all = new Set();
for (const B of [Array, R.PyDict, R.PySet, R.PyFrozenSet, R.PyBytes, R.PyByteArray, R.PyComplex]) {
    for (const n of R.__pySubJsNamesOf(B)) all.add(n);
}
__PLANT__
console.log(JSON.stringify([...all].sort()));
"#;

fn missing_from_codegen(plant: &str) -> Vec<String> {
    let runtime = parse_list(&node_json(&CENSUS_JS.replace("__PLANT__", plant)));
    assert!(
        runtime.len() > 50,
        "the runtime census is implausibly small: {runtime:?}"
    );
    let codegen: BTreeSet<String> = pyths_codegen_js::emit::JS_SHIELD_NAMES
        .iter()
        .map(|s| s.to_string())
        .collect();
    runtime.difference(&codegen).cloned().collect()
}

#[test]
fn codegen_shield_names_cover_the_runtime_census() {
    if !node_available() {
        eprintln!("skip: node unavailable");
        return;
    }
    let missing = missing_from_codegen("");
    assert!(
        missing.is_empty(),
        "runtime.js shields JS names the codegen's JS_SHIELD_NAMES lacks (a `self.<name>(…)` on a \
         builtin subclass would reach the JS method): {missing:?}"
    );
    // every name the census pins is a real JS method of some representation (spot rows)
    for n in [
        "push", "fill", "map", "filter", "find", "at", "join", "slice", "set", "has", "delete",
        "entries", "subarray",
    ] {
        assert!(
            pyths_codegen_js::emit::JS_SHIELD_NAMES.contains(&n),
            "{n} not in JS_SHIELD_NAMES"
        );
    }
}

/// Paired NEGATIVE control: a planted runtime census name absent from the codegen list is RED.
#[test]
fn shield_census_check_catches_a_planted_name() {
    if !node_available() {
        eprintln!("skip: node unavailable");
        return;
    }
    let missing = missing_from_codegen(r#"all.add("plantedJsMethod");"#);
    assert_eq!(missing, vec!["plantedJsMethod".to_string()]);
}

#[test]
fn static_primitive_names_equal_the_box_protocol() {
    if !node_available() {
        eprintln!("skip: node unavailable");
        return;
    }
    for kind in ["str", "int", "float"] {
        let js = format!(
            r#"import * as R from "__RT__";
const a = [...new Set(R.__pySubPrimNames("{kind}"))].sort();
const b = [...new Set(R.__pySubBoxNames("{kind}"))].sort();
console.log(JSON.stringify([a.join(","), b.join(",")]));"#
        );
        let out = node_json(&js);
        let v: Vec<&str> = out
            .trim_matches(|c| c == '[' || c == ']')
            .splitn(2, "\",\"")
            .collect();
        assert_eq!(v.len(), 2, "{out}");
        let (a, b) = (v[0].trim_matches('"'), v[1].trim_matches('"'));
        assert_eq!(
            a, b,
            "{kind}: the static unbound-name list (__pySubPrimNames) differs from the box protocol \
             (__pySubBoxNames) -- the type object would answer a name the box lacks, or miss one"
        );
    }
}

/// r1 B5: the codegen's class-metadata dunder list (a raw store) equals the runtime installer's.
#[test]
fn class_meta_dunders_agree() {
    if !node_available() {
        eprintln!("skip: node unavailable");
        return;
    }
    let runtime = parse_list(&node_json(
        r#"import * as R from "__RT__"; console.log(JSON.stringify([...R.__PY_CLASS_META_DUNDERS].sort()));"#,
    ));
    let codegen: BTreeSet<String> = pyths_codegen_js::emit::CLASS_META_DUNDERS
        .iter()
        .map(|s| s.to_string())
        .collect();
    assert_eq!(
        runtime, codegen,
        "runtime.js __PY_CLASS_META_DUNDERS and emit.rs CLASS_META_DUNDERS drifted"
    );
}
