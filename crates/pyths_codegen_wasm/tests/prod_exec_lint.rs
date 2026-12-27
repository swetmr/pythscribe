//! WASM production gate G1 (spec 29-09-26, plan §G1.2): "a lint checks that no
//! instruction push bypasses the instrumented emission path". The emitter has ONE
//! instruction sink, `emit::Function::instruction` (the `#[track_caller]` probe
//! site); every other `wasm_encoder::Function` use in the lowering code would be a
//! push the `prod-exec` probes cannot see. Always on (not feature-gated), so the
//! invariant holds on the shipped source, not only in instrumented builds.

use std::path::Path;

/// The lowering scope is READ from `tools/prod_exec/regions.py` (`SCOPE` / `EXCLUDED`), the ONE list the
/// reach run's region set uses: a copy here drifted (spine M3's `engine.rs` built its batch entry on a raw
/// `wasm_encoder::Function`, outside both lists, so neither this lint nor the reach run saw it -- review r1).
fn regions_py_lists() -> (Vec<String>, Vec<String>) {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tools/prod_exec/regions.py");
    let src = std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{}: {e}", p.display()));
    let block = |open: &str, close: &str| -> Vec<String> {
        let start = src
            .find(open)
            .unwrap_or_else(|| panic!("regions.py has no `{open}`"));
        let body = &src[start + open.len()..];
        // the list closes at a line that is only its bracket (a comment may contain `]`)
        let body = &body[..body.find(close).expect("the list closes")];
        body.split("f\"{CRATE}/")
            .skip(1)
            .map(|s| s[..s.find('"').expect("a quoted path")].to_string())
            .collect()
    };
    (
        block(
            "SCOPE = [",
            "
]",
        ),
        block(
            "EXCLUDED = {",
            "
}",
        ),
    )
}

/// Every `src/*.rs` that names `wasm_encoder` but is in NEITHER list (a lowering file outside the gate).
fn unlisted_encoder_files(
    scope: &[String],
    excluded: &[String],
    files: &[(String, String)],
) -> Vec<String> {
    files
        .iter()
        .filter(|(rel, src)| {
            src.contains("wasm_encoder") && !scope.contains(rel) && !excluded.contains(rel)
        })
        .map(|(rel, _)| rel.clone())
        .collect()
}

fn crate_src_files() -> Vec<(String, String)> {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut out: Vec<(String, String)> = std::fs::read_dir(&dir)
        .expect("src/")
        .filter_map(|e| e.ok())
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x == "rs"))
        .map(|p| {
            let rel = format!("src/{}", p.file_name().unwrap().to_string_lossy());
            (rel, std::fs::read_to_string(&p).unwrap())
        })
        .collect();
    out.sort();
    out
}

#[test]
fn every_encoder_file_is_in_the_lowering_scope_or_excluded() {
    let (scope, excluded) = regions_py_lists();
    assert!(
        scope.contains(&"src/emit.rs".to_string()) && scope.contains(&"src/engine.rs".to_string()),
        "{scope:?}"
    );
    let bad = unlisted_encoder_files(&scope, &excluded, &crate_src_files());
    assert!(
        bad.is_empty(),
        "files naming wasm_encoder outside regions.py SCOPE / EXCLUDED: {bad:?}"
    );
}

#[test]
fn control_an_unlisted_encoder_file_is_red() {
    // the paired control: the pre-fix shape (a new lowering file on a raw encoder, in neither list) is caught
    let (scope, excluded) = regions_py_lists();
    let files = vec![(
        "src/new_lowering.rs".to_string(),
        "let mut f = wasm_encoder::Function::new(vec![]);".to_string(),
    )];
    assert_eq!(
        unlisted_encoder_files(&scope, &excluded, &files),
        vec!["src/new_lowering.rs".to_string()]
    );
}

/// The item lists of every `use wasm_encoder::{...};` / `use wasm_encoder::X;` in `src`.
fn regex_use_items(src: &str) -> Vec<Vec<String>> {
    let mut out = Vec::new();
    let mut rest = src;
    while let Some(i) = rest.find("use wasm_encoder::") {
        let after = &rest[i + "use wasm_encoder::".len()..];
        let end = after.find(';').unwrap_or(after.len());
        let body = after[..end]
            .trim()
            .trim_start_matches('{')
            .trim_end_matches('}');
        out.push(
            body.split(',')
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .collect(),
        );
        rest = &after[end..];
    }
    out
}

fn read(rel: &str) -> String {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join(rel);
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{}: {e}", p.display()))
}

#[test]
fn the_emitter_has_exactly_one_instruction_sink() {
    let mut raw_ctor = 0usize; // `wasm_encoder::Function::new(` — the wrapper's own
    let mut raw_push = 0usize; // `.inner.instruction(` — the wrapper's own + the probe bump
    let mut raw_type = 0usize; // any other mention of the raw encoder type
    let (scope, _) = regions_py_lists();
    for rel in scope.iter().map(String::as_str) {
        let src = read(rel);
        for (n, line) in src.lines().enumerate() {
            let t = line.trim_start();
            if t.starts_with("//") {
                continue;
            }
            if line.contains("wasm_encoder::Function::new(") {
                raw_ctor += 1;
                assert_eq!(
                    rel,
                    "src/emit.rs",
                    "{rel}:{}: raw encoder constructed",
                    n + 1
                );
            } else if line.contains("wasm_encoder::Function") {
                raw_type += 1;
                assert_eq!(
                    rel,
                    "src/emit.rs",
                    "{rel}:{}: raw encoder type named",
                    n + 1
                );
            }
            if line.contains(".inner.instruction(") {
                raw_push += 1;
                assert_eq!(rel, "src/emit.rs", "{rel}:{}: raw push", n + 1);
            }
        }
        // Nobody but the wrapper may IMPORT the raw `wasm_encoder::Function` (fdivmod.rs did,
        // and its three internal functions bypassed the probes until this lint caught it).
        for m in regex_use_items(&src) {
            assert!(
                !m.iter()
                    .any(|item| item == "Function" || item.starts_with("Function as")),
                "{rel}: `Function` imported from wasm_encoder bypasses the sink: {m:?}"
            );
        }
    }
    assert_eq!(raw_ctor, 1, "exactly one raw `wasm_encoder::Function::new`");
    // The wrapper's `instruction` plus the four pushes of the probe bump (prod-exec).
    assert_eq!(
        raw_push, 5,
        "raw `.inner.instruction(` pushes: wrapper + 4 probe bumps"
    );
    // The field declaration + the `encoder()` accessor's return type.
    assert!(
        raw_type <= 2,
        "unexpected raw encoder type uses: {raw_type}"
    );
    // And the sink is the track_caller probe site.
    let emit = read("src/emit.rs");
    let sink = emit
        .find("pub(crate) fn instruction(&mut self, i: &Instruction)")
        .expect("the sink exists");
    let before = &emit[sink.saturating_sub(200)..sink];
    assert!(
        before.contains("#[track_caller]"),
        "the ONE sink must be #[track_caller] (the probe key is its caller's location)"
    );
}
