//! E9: `int(s)` / `int(s, base)` / `float(s)` in engine kernels (`str_ucd.rs`, `emit_str_parse`), at the codegen boundary. GREEN: a
//! parse kernel publishes with an EMPTY import section (the NUM parse entries are linked by `crm::publish`) and
//! verifies; the scalar `@wasm` str subset keeps its catch-all refusal, text unchanged; the forms CPython rejects or
//! the engine does not model are keyed refusals; `try` / `except` / `else` compiles. Paired controls (test-faults):
//! `engine_parse_unlinked` (no NUM placeholder: the lowering's ICE, never a module) and `engine_try_else_dropped`
//! (the WASM backend's `try/else` refusal comes back). The value-level oracle is the generated sweep
//! (`tests/pythscribe/data_engine/e9_parse_sweep.py`).

use pyths_codegen_wasm::crm::Options;
use pyths_codegen_wasm::engine::{self, EngineSpec};

fn engine_compile(src: &str, spec: &str) -> Result<Vec<u8>, engine::EngineRefusal> {
    let module = pyths_parser::parse(src).expect("parse");
    let helpers = pyths_parser::parse(&engine::helper_source()).expect("helpers parse");
    let spec = EngineSpec::parse(spec).expect("spec");
    pyths_codegen_wasm::codegen_engine_with(&module, &helpers, &spec, &Options::default(), None)
        .map(|o| o.wasm)
}

fn imports(bytes: &[u8]) -> Vec<String> {
    let mut out = vec![];
    for p in wasmparser::Parser::new(0).parse_all(bytes) {
        if let Ok(wasmparser::Payload::ImportSection(r)) = p {
            for i in r.into_iter().flatten() {
                out.push(format!("{}.{}", i.module, i.name));
            }
        }
    }
    out
}

const INT_S: &str = "def k(s: str) -> int:\n    try:\n        return int(s)\n    except ValueError:\n        return 0\n";
const FLOAT_S: &str = "def k(s: str) -> float:\n    return float(s)\n";
const INT_BASE: &str = "def k(s: str) -> int:\n    return int(s, 16)\n";

#[test]
fn test_e9_parse_kernels_publish_with_no_import() {
    for src in [INT_S, FLOAT_S, INT_BASE] {
        let w = engine_compile(src, "k:str").unwrap_or_else(|e| panic!("{src}: {}", e.message));
        assert!(imports(&w).is_empty(), "{src}: {:?}", imports(&w));
        pyths_codegen_wasm::crm::verify_final(&w).expect("the published module verifies");
    }
}

#[test]
fn test_e9_parse_kernel_is_larger_than_its_parse_free_twin() {
    // the NUM unit is linked only when used (R-A4-57's rule for the parse entries)
    let with = engine_compile(INT_S, "k:str").expect("compiles");
    let without =
        engine_compile("def k(s: str) -> int:\n    return len(s)\n", "k:str").expect("compiles");
    assert!(
        with.len() > without.len() + 1000,
        "{} vs {}",
        with.len(),
        without.len()
    );
}

#[test]
fn test_e9_scalar_str_subset_keeps_its_refusal() {
    let m =
        pyths_parser::parse("@wasm\ndef k(s: str) -> int:\n    return int(s)\n").expect("parse");
    let o = pyths_codegen_wasm::codegen_wasm(&m);
    let why = o
        .rejected_functions
        .iter()
        .find(|(n, _)| n == "k")
        .map(|(_, r)| r.clone())
        .expect("refused on the scalar path");
    assert!(
        why.contains(
            "a str argument to a builtin (int() / float() / str() of a str are not compiled yet)"
        ),
        "{why}"
    );
}

#[test]
fn test_e9_unmodelled_forms_are_keyed_refusals() {
    for (src, needle) in [
        ("def k(x: int) -> int:\n    return int(x, 2)\n", ""),
        (
            "def k(s: str) -> int:\n    return int(s, 2.5)\n",
            "whose base is not an int / bool value",
        ),
        (
            "def k(s: str) -> float:\n    return float(s, 2)\n",
            "with this number of arguments",
        ),
        (
            "def k(s: str) -> int:\n    return int(s, base=2)\n",
            "keyword argument",
        ),
    ] {
        let e = engine_compile(
            src,
            if src.contains("x: int") {
                "k:int"
            } else {
                "k:str"
            },
        )
        .expect_err(src);
        assert_eq!(e.reason, engine::R_NOT_COMPILABLE, "{src}: {}", e.message);
        assert!(e.message.contains(needle), "{src}: {}", e.message);
    }
}

#[test]
fn test_e9_try_except_else_compiles() {
    let src = "def k(s: str) -> int:\n    try:\n        v = int(s)\n    except ValueError:\n        return 0\n    else:\n        return v + 1\n";
    let w = engine_compile(src, "k:str").unwrap_or_else(|e| panic!("{}", e.message));
    assert!(imports(&w).is_empty());
    // `finally` stays refused
    let e = engine_compile(
        "def k(s: str) -> int:\n    try:\n        return int(s)\n    except ValueError:\n        return 0\n    else:\n        return 1\n    finally:\n        pass\n",
        "k:str",
    )
    .expect_err("try/finally");
    assert!(e.message.contains("finally"), "{}", e.message);
}

#[cfg(feature = "test-faults")]
#[test]
fn test_e9_control_parse_unlinked_is_red() {
    pyths_codegen_wasm::test_faults::set_thread(Some("engine_parse_unlinked"));
    let r = std::panic::catch_unwind(|| engine_compile(INT_S, "k:str"));
    pyths_codegen_wasm::test_faults::set_thread(None);
    assert!(
        !matches!(r, Ok(Ok(_))),
        "without the parse placeholder no module may be published"
    );
}

#[cfg(feature = "test-faults")]
#[test]
fn test_e9_control_try_else_dropped_is_red() {
    pyths_codegen_wasm::test_faults::set_thread(Some("engine_try_else_dropped"));
    let src = "def k(s: str) -> int:\n    try:\n        v = int(s)\n    except ValueError:\n        return 0\n    else:\n        return v + 1\n";
    let r = engine_compile(src, "k:str");
    pyths_codegen_wasm::test_faults::set_thread(None);
    let e = r.expect_err("the desugar removed: try/else refused again");
    assert!(e.message.contains("try/else"), "{}", e.message);
}
