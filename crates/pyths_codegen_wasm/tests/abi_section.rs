//! M2.1 (spec 13-09-26-lib-selfcontained-pip-wheel §5.6): the emitted module carries
//! the `pyths.abi` custom section + the exported immutable `__pyths_abi` global, and
//! the generated glue inlines the SAME constants — all from the one source `abi.rs`.
//! The round trip is asserted BYTE-EXACT against ONE committed golden (spine 2.7a M-B: the
//! payload carries the per-export `exports` rows LAST), so the emit path cannot drop, reorder
//! or re-spell a field. Spine 2.7a M-C: the optimizer section rule's verdict table.

use pyths_codegen_wasm::abi;
use pyths_codegen_wasm::optimize::preserve_sections;
use pyths_codegen_wasm::{codegen_wasm, generate_bridge_js};
use wasmparser::{ExternalKind, Operator, Parser, Payload, ValType};

const SRC: &str = "def hello(x: float) -> float:\n    return x * 2.0 + 1.0\n";

/// The golden module (spine 2.7a M-B): a scalar export, a NARROWED list write (`[1]`), an ESCAPING
/// list (`mutates_reason` set, every list param), and an `Array` kernel (`frozen` is the G-B1 constant
/// `false` since #493b Mb1a: the column is kept, no schema bump) — every row field shape.
const ROWS_SRC: &str = concat!(
    "def hello(x: float) -> float:\n    return x * 2.0 + 1.0\n\n",
    "def reverse_list(src: list[int], out: list[int], n: int) -> int:\n",
    "    for i in range(n):\n        out[i] = src[n - 1 - i]\n    return n\n\n",
    "def alias_w(out: list[int]) -> int:\n    tmp = out\n    tmp[0] = 7\n    return 0\n\n",
    "def downscale_nn(img: Array[uint8, 2], scale: int, oh: int, ow: int, out: Array[uint8, 2]) -> int:\n",
    "    for oy in range(oh):\n        iy = oy * scale\n        for ox in range(ow):\n",
    "            ix = ox * scale * 3\n            o = ox * 3\n",
    "            out[oy][o] = img[iy][ix]\n            out[oy][o + 1] = img[iy][ix + 1]\n",
    "            out[oy][o + 2] = img[iy][ix + 2]\n    return oh * ow\n",
);

/// THE committed golden `pyths.abi` payload of `ROWS_SRC`. `{COMPILER}` is the ONE substituted token
/// (the workspace version, bumped by `scripts/set_version.py`); every other byte is literal.
const GOLDEN_SECTION: &str = concat!(
    r#"{"abi":1,"list_layout":"pyths-0.2.4-list-v1","array_layout":"pyths-0.2.5-array-v2","compiler":"{COMPILER}","history":[[1,"pyths-0.2.4-list-v1","pyths-0.2.5-array-v2"]],"exports":[{"name":"hello","kind":"scalar","kernel":"K1","params":["float"],"returns":"float","mutates":[],"mutates_reason":null,"frozen":false,"numrepr":null},"#,
    r#"{"name":"reverse_list","kind":"scalar","kernel":"K1","params":["list[int]","list[int]","int"],"returns":"int","mutates":[1],"mutates_reason":null,"frozen":false,"numrepr":null},"#,
    r#"{"name":"alias_w","kind":"scalar","kernel":"K1","params":["list[int]"],"returns":"int","mutates":[0],"mutates_reason":"Alias: list parameter `out` escapes (it flows into a value the write-back cannot see)","frozen":false,"numrepr":null},"#,
    r#"{"name":"downscale_nn","kind":"scalar","kernel":"K1","params":["Array[uint8, 2]","int","int","int","Array[uint8, 2]"],"returns":"int","mutates":[4],"mutates_reason":null,"frozen":false,"numrepr":null}]}"#,
);

fn golden() -> String {
    GOLDEN_SECTION.replace("{COMPILER}", abi::COMPILER_VERSION)
}

/// Does the module carry exactly ONE `pyths.abi` section whose three contract fields
/// (`abi`, `list_layout`, `array_layout` — the pip runtime's `CONTRACT_FIELDS`) equal this
/// compiler's constants? Per-module fields (`compiler`, `history`, `exports`) are ignored
/// (spine 2.7a §1.7: the section is no longer a per-compiler constant once it carries rows).
/// TEST-ONLY (review r1 SF3): its sole consumer is this file, so it lives here, outside the shipped
/// lowering scope the G1 production gate evidences (`tools/prod_exec/regions.py::SCOPE`).
fn has_current_abi_contract(bytes: &[u8]) -> bool {
    let secs = abi::read_abi_sections(bytes);
    if secs.len() != 1 {
        return false;
    }
    let Ok(got) = serde_json::from_slice::<serde_json::Value>(&secs[0]) else {
        return false;
    };
    // `as_u64` is None for a JSON float (`1.0`) or bool: only a genuine integer major matches.
    got.get("abi").and_then(serde_json::Value::as_u64) == Some(u64::from(abi::PYTHS_ABI_MAJOR))
        && got.get("list_layout").and_then(serde_json::Value::as_str)
            == Some(abi::LIST_LAYOUT_VERSION)
        && got.get("array_layout").and_then(serde_json::Value::as_str)
            == Some(abi::ARRAY_LAYOUT_VERSION)
}

/// The ONE `pyths.abi` payload of `src` as shipped (exactly one section, else panic).
fn shipped_section(src: &str) -> Vec<u8> {
    let secs = abi::read_abi_sections(&compile(src).wasm);
    assert_eq!(secs.len(), 1, "exactly one pyths.abi section");
    secs[0].clone()
}

fn compile(src: &str) -> pyths_codegen_wasm::WasmCodegenOutput {
    let module = pyths_parser::parse(src).expect("parse");
    let out = codegen_wasm(&module);
    assert!(
        !out.wasm.is_empty(),
        "rejected: {:?}",
        out.rejected_functions
    );
    wasmparser::validate(&out.wasm).expect("emitted module validates");
    out
}

#[test]
fn emitted_section_roundtrips_abi_rs_byte_exact() {
    let out = compile(ROWS_SRC);
    assert_eq!(
        out.compiled_functions.len(),
        4,
        "the golden module admits all four kernels: {:?}",
        out.rejected_functions
    );
    // via the dependency-free reader (what the shipped-section differential and hosts read)
    let secs = abi::read_abi_sections(&out.wasm);
    assert_eq!(secs.len(), 1, "exactly one pyths.abi section");
    assert_eq!(
        std::str::from_utf8(&secs[0]).unwrap(),
        golden(),
        "the shipped section drifted from the committed golden"
    );
    // the writer's own vector IS the shipped table
    assert_eq!(
        secs[0],
        abi::abi_section_json_with_exceptions(&out.exports_rows, &out.exception_rows).as_bytes()
    );
    assert!(has_current_abi_contract(&out.wasm));
    // via wasmparser (an independent decoder of the same bytes)
    let mut seen = Vec::new();
    for payload in Parser::new(0).parse_all(&out.wasm) {
        if let Payload::CustomSection(c) = payload.expect("payload") {
            if c.name() == abi::ABI_SECTION_NAME {
                seen.push(c.data().to_vec());
            }
        }
    }
    assert_eq!(seen.len(), 1);
    assert_eq!(seen[0], golden().as_bytes());
    let text = std::str::from_utf8(&seen[0]).unwrap();
    assert!(text.starts_with(&format!("{{\"abi\":{},\"list_layout\":\"{}\",\"array_layout\":\"{}\",\"compiler\":\"{}\",\"history\":[",
        abi::PYTHS_ABI_MAJOR, abi::LIST_LAYOUT_VERSION, abi::ARRAY_LAYOUT_VERSION, abi::COMPILER_VERSION)), "{text}");
}

#[test]
fn exported_abi_global_is_immutable_i32_equal_to_major() {
    let out = compile(SRC);
    let mut global_index: Option<u32> = None;
    let mut globals: Vec<(bool, ValType, i32)> = Vec::new();
    for payload in Parser::new(0).parse_all(&out.wasm) {
        match payload.expect("payload") {
            Payload::ExportSection(r) => {
                for e in r {
                    let e = e.expect("export");
                    if e.name == abi::ABI_GLOBAL_EXPORT {
                        assert_eq!(
                            e.kind,
                            ExternalKind::Global,
                            "__pyths_abi must be a global export"
                        );
                        global_index = Some(e.index);
                    }
                }
            }
            Payload::GlobalSection(r) => {
                for g in r {
                    let g = g.expect("global");
                    let mut ops = g.init_expr.get_operators_reader();
                    let v = match ops.read().expect("init op") {
                        Operator::I32Const { value } => value,
                        other => panic!("unexpected init expr {other:?}"),
                    };
                    globals.push((g.ty.mutable, g.ty.content_type, v));
                }
            }
            _ => {}
        }
    }
    let idx = global_index.expect("the module exports __pyths_abi") as usize;
    let (mutable, ty, value) = globals[idx];
    assert!(!mutable, "__pyths_abi must be immutable");
    assert_eq!(ty, ValType::I32);
    assert_eq!(value, abi::PYTHS_ABI_MAJOR as i32);
    // and it is the LAST global, so no pre-existing global index moved
    assert_eq!(idx, globals.len() - 1);
}

#[test]
fn glue_inlines_the_same_constants_and_checks_before_handing_out_exports() {
    let out = compile(SRC);
    let glue = generate_bridge_js(&out, "./hello.wasm", None);
    let expect = format!(
        "const __PYTHS_ABI = {{ abi: {}, list_layout: {:?}, array_layout: {:?} }};",
        abi::PYTHS_ABI_MAJOR,
        abi::LIST_LAYOUT_VERSION,
        abi::ARRAY_LAYOUT_VERSION
    );
    assert!(
        glue.contains(&expect),
        "glue must inline __PYTHS_ABI from abi.rs:\n{glue}"
    );
    assert!(
        glue.contains("WebAssembly.Module.customSections(module, \"pyths.abi\")"),
        "{glue}"
    );
    // the check runs on the COMPILED module BEFORE instantiation (codex m2 blocker: instantiation
    // runs `start`; a wrong-ABI module must be refused before it can execute), and before exports
    assert_compile_check_instantiate_order(&glue);
    // every field is compared independently (a dropped-field mutant is what §G-ABI-3 (v)/(vi) catch)
    assert!(
        glue.contains("for (const f of ['abi', 'list_layout', 'array_layout'])"),
        "{glue}"
    );
    // the const is declared before the loader's top-level await (TDZ)
    let decl = glue.find("const __PYTHS_ABI").unwrap();
    let loader = glue.find("const __wasm = await").unwrap();
    assert!(decl < loader);
}

/// The loader's execution order, pinned as TEXT: the module is COMPILED (never
/// compile+instantiate in one step), `__checkPythsAbi` runs on that module, and
/// `WebAssembly.instantiate(__module, imports)` — the call that runs `start` —
/// comes strictly after the check. The behavioral twin (a wrong-ABI module with an
/// `unreachable` start function, run under Node) is
/// `tests/pythscribe/test_wheel_m2.py::test_abi5_*` — a text pin alone would be
/// vacuous against a loader that re-orders semantics without renaming.
fn assert_compile_check_instantiate_order(glue: &str) {
    let check = glue
        .find("__checkPythsAbi(__module);")
        .expect("loader checks the compiled module");
    let inst = glue
        .find("const __instance = await WebAssembly.instantiate(__module, imports);")
        .expect("loader instantiates the CHECKED module");
    let ret = glue
        .find("return __instance.exports;")
        .expect("loader returns exports");
    assert!(
        check < inst && inst < ret,
        "order must be check < instantiate < return:\n{glue}"
    );
    // no one-step compile+instantiate anywhere: those run `start` before any check could
    for forbidden in [
        "WebAssembly.instantiate(bytes",
        "WebAssembly.instantiate(__wasm_bytes",
        "WebAssembly.instantiateStreaming",
        "new WebAssembly.Instance(",
    ] {
        assert!(
            !glue.contains(forbidden),
            "{forbidden} instantiates before the ABI check:\n{glue}"
        );
    }
    // and the compile step precedes the check
    let compile_at = ["WebAssembly.compile(", "WebAssembly.compileStreaming("]
        .iter()
        .filter_map(|s| glue.find(s))
        .min()
        .expect("loader compiles the module");
    assert!(compile_at < check);
}

#[test]
fn every_bridge_target_compiles_then_checks_then_instantiates() {
    use pyths_codegen_wasm::bridge::BridgeTarget;
    let out = compile(SRC);
    for t in [
        BridgeTarget::Browser,
        BridgeTarget::CloudflareWorkers,
        BridgeTarget::Wasi,
        BridgeTarget::Deno,
    ] {
        let glue = pyths_codegen_wasm::generate_bridge_for_target(t, "./hello.wasm", &out);
        assert!(glue.contains("const __PYTHS_ABI = {"), "{t:?}");
        assert_compile_check_instantiate_order(&glue);
    }
}

#[test]
fn a_module_without_the_section_is_not_current_and_a_second_copy_is_ambiguous() {
    let out = compile(SRC);
    // strip: rebuild the module bytes without the custom section
    let mut stripped = out.wasm[..8].to_vec();
    let mut i = 8;
    while i < out.wasm.len() {
        let id = out.wasm[i];
        let mut j = i + 1;
        let mut size: u32 = 0;
        let mut shift = 0;
        loop {
            let b = out.wasm[j];
            j += 1;
            size |= u32::from(b & 0x7f) << shift;
            shift += 7;
            if b & 0x80 == 0 {
                break;
            }
        }
        let end = j + size as usize;
        if id != 0 {
            stripped.extend_from_slice(&out.wasm[i..end]);
        }
        i = end;
    }
    wasmparser::validate(&stripped).expect("stripped module still validates");
    assert!(abi::read_abi_sections(&stripped).is_empty());
    assert!(!has_current_abi_contract(&stripped));
    // the shipped (tabled) module IS current: the contract fields match, the rows are per-module
    assert!(has_current_abi_contract(&out.wasm));
    // a second copy is ambiguous — even the rows-less constant form
    let mut twice = out.wasm.clone();
    twice.extend_from_slice(&abi::abi_section_bytes());
    assert_eq!(abi::read_abi_sections(&twice).len(), 2);
    assert!(!has_current_abi_contract(&twice));
    // per-module fields are IGNORED (the rows-less contract form alone is current); a contract field
    // is NOT: an altered layout label, a float / bool / different major, or a non-JSON payload is not
    let with = |payload: &str| {
        let mut m = stripped.clone();
        m.extend_from_slice(&custom_section(abi::ABI_SECTION_NAME, payload.as_bytes()));
        m
    };
    let base = abi::abi_section_json();
    assert!(has_current_abi_contract(&with(&base)));
    let major = format!("\"abi\":{}", abi::PYTHS_ABI_MAJOR);
    for altered in [
        base.replace(abi::LIST_LAYOUT_VERSION, "pyths-9.9.9-list-v9"),
        base.replace(abi::ARRAY_LAYOUT_VERSION, "pyths-9.9.9-array-v9"),
        base.replacen(&major, &format!("{major}.0"), 1),
        base.replacen(&major, "\"abi\":true", 1),
        base.replacen(&major, &format!("\"abi\":{}", abi::PYTHS_ABI_MAJOR + 1), 1),
        "not json".to_string(),
    ] {
        assert_ne!(altered, base);
        assert!(!has_current_abi_contract(&with(&altered)), "{altered}");
    }
}

fn leb128(mut v: u32, out: &mut Vec<u8>) {
    loop {
        let b = (v & 0x7f) as u8;
        v >>= 7;
        if v == 0 {
            out.push(b);
            return;
        }
        out.push(b | 0x80);
    }
}

fn custom_section(name: &str, payload: &[u8]) -> Vec<u8> {
    let mut body = Vec::new();
    leb128(name.len() as u32, &mut body);
    body.extend_from_slice(name.as_bytes());
    body.extend_from_slice(payload);
    let mut sec = vec![0u8];
    leb128(body.len() as u32, &mut sec);
    sec.extend_from_slice(&body);
    sec
}

/// The golden's OWN negative control: the golden with a single byte flipped (at several positions)
/// no longer equals the shipped section, so the byte-exact pin is not vacuous.
#[test]
fn control_golden_one_byte_edit_is_red() {
    let shipped = shipped_section(ROWS_SRC);
    assert_eq!(shipped, golden().as_bytes());
    let g = golden().into_bytes();
    let first_row = g.windows(9).position(|w| w == b"\"exports\"").unwrap();
    for at in [0, first_row + 12, g.len() / 2, g.len() - 1] {
        let mut edited = g.clone();
        edited[at] ^= 0x01;
        assert_ne!(
            shipped, edited,
            "a one-byte edit at {at} of the golden must not match"
        );
    }
}

// ---- spine 2.7a M-C: the optimizer section rule (Rust copy) over the SHARED fixtures + table ----

fn root() -> std::path::PathBuf {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn json(rel: &str) -> serde_json::Value {
    let text = std::fs::read_to_string(root().join(rel)).unwrap_or_else(|e| panic!("{rel}: {e}"));
    serde_json::from_str(&text).unwrap()
}

fn unhex(s: &str) -> Vec<u8> {
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
        .collect()
}

/// `(id, input, candidate)` for every committed fixture, sorted by id.
fn optimizer_fixtures() -> Vec<(String, Vec<u8>, Vec<u8>)> {
    let doc = json("tests/fixtures/spine_2_7a/abi_optimizer_fixtures.json");
    let mut out: Vec<_> = doc["fixtures"]
        .as_object()
        .unwrap()
        .iter()
        .map(|(id, f)| {
            (
                id.clone(),
                unhex(f["input"].as_str().unwrap()),
                unhex(f["candidate"].as_str().unwrap()),
            )
        })
        .collect();
    out.sort();
    out
}

/// The Rust copy's verdict on one fixture, in the table's spelling, plus a violation of the (a)/(b)
/// payload rule ("exactly one section, PAYLOAD-equal to the INPUT's") when the candidate is adopted.
fn rust_verdict(input: &[u8], candidate: &[u8]) -> (String, Option<String>) {
    match preserve_sections(input, candidate) {
        Err(r) => (format!("refuse:{}", r.reason_id()), None),
        Ok(fin) => {
            let want = abi::read_abi_sections(input);
            let got = abi::read_abi_sections(&fin);
            let ok = got.len() == 1 && want.len() == 1 && got[0] == want[0];
            let bad = (!ok).then(|| {
                format!(
                    "final carries {} pyths.abi section(s); payload-equal to the input: {}",
                    got.len(),
                    got.first() == want.first()
                )
            });
            let verdict = if fin == candidate { "keep" } else { "reappend" };
            (verdict.to_string(), bad)
        }
    }
}

fn rust_table_failures() -> Vec<String> {
    let table = json("tests/fixtures/abi_optimizer_verdicts.json");
    let fixtures = optimizer_fixtures();
    let ids: Vec<&str> = fixtures.iter().map(|(id, _, _)| id.as_str()).collect();
    assert_eq!(
        ids,
        ["a", "b", "c", "c2", "d", "e", "f"],
        "the fixture set is a, b, c, c' (c2), d, e, f"
    );
    let mut bad = Vec::new();
    for (id, input, candidate) in &fixtures {
        let want = table["verdicts"][id.as_str()]
            .as_str()
            .unwrap_or_else(|| panic!("no verdict for {id}"));
        let (got, payload) = rust_verdict(input, candidate);
        if got != want {
            bad.push(format!("{id}: Rust says {got}, the table says {want}"));
        }
        if let Some(p) = payload {
            bad.push(format!("{id}: {p}"));
        }
    }
    bad
}

#[test]
fn optimizer_verdict_table_rust() {
    let bad = rust_table_failures();
    assert!(
        bad.is_empty(),
        "optimize.rs::preserve_sections vs the committed table:\n{}",
        bad.join("\n")
    );
}

/// The fixtures are what their ids claim (the table's OWN control), counted independently by the abi
/// reader and the ownership-marker scan.
#[test]
fn optimizer_fixtures_are_what_they_claim() {
    let abi_count = |b: &[u8]| abi::read_abi_sections(b).len();
    let marked = pyths_codegen_wasm::optimize::has_generated_marker;
    let f: std::collections::HashMap<String, (Vec<u8>, Vec<u8>)> = optimizer_fixtures()
        .into_iter()
        .map(|(id, i, c)| (id, (i, c)))
        .collect();
    assert_eq!(
        (
            abi_count(&f["a"].0),
            abi_count(&f["a"].1),
            marked(&f["a"].1)
        ),
        (1, 0, false)
    );
    assert_eq!(f["b"].0, f["b"].1);
    assert_eq!(abi_count(&f["c"].1), 1);
    assert_ne!(
        abi::read_abi_sections(&f["c"].1)[0],
        abi::read_abi_sections(&f["c"].0)[0]
    );
    assert_eq!(abi_count(&f["c2"].1), 2);
    assert_eq!(
        abi::read_abi_sections(&f["c2"].1)[0],
        abi::read_abi_sections(&f["c2"].0)[0]
    );
    assert_eq!((abi_count(&f["d"].0), marked(&f["d"].0)), (0, true));
    assert_eq!(abi_count(&f["e"].0), 2);
    for (id, (i, _)) in &f {
        assert!(marked(i), "{id}: every input carries the ownership marker");
    }
}

// ---- the compiler mutants of M-B / M-C, delivered through the `test_faults` registry ----

#[cfg(feature = "test-faults")]
mod faulted {
    use super::*;
    use pyths_codegen_wasm::test_faults::set_thread;

    /// `abi_rows_dropped`: the module ships the rows-less contract form -> the golden is RED.
    #[test]
    fn control_abi_rows_dropped_turns_the_golden_red() {
        set_thread(Some("abi_rows_dropped"));
        let shipped = shipped_section(ROWS_SRC);
        set_thread(None);
        eprintln!(
            "[abi_rows_dropped] golden RED: shipped {} bytes (rows-less) vs golden {} bytes",
            shipped.len(),
            golden().len()
        );
        assert_ne!(
            shipped,
            golden().as_bytes(),
            "the golden must catch a writer that drops the rows"
        );
        assert_eq!(shipped, abi::abi_section_json().as_bytes());
    }

    /// `constant_section_reappend`: (a)'s re-append is the rows-less CONSTANT -> RED on (a), and only
    /// there (no other fixture re-appends).
    #[test]
    fn control_constant_section_reappend_turns_a_red() {
        set_thread(Some("constant_section_reappend"));
        let bad = rust_table_failures();
        set_thread(None);
        eprintln!("[constant_section_reappend] table RED: {bad:?}");
        assert!(
            bad.iter().any(|b| b.starts_with("a: final carries")),
            "{bad:?}"
        );
        assert!(bad.iter().all(|b| b.starts_with("a:")), "{bad:?}");
    }
}
