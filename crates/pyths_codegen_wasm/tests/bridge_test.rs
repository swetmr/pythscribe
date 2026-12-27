use std::collections::{BTreeMap, BTreeSet};

use pyths_codegen_wasm::types::WasmType;
use pyths_codegen_wasm::{generate_bridge_js, WasmCodegenOutput, WasmExportInfo};

fn make_output(exports: Vec<WasmExportInfo>, needs_pow: bool) -> WasmCodegenOutput {
    // Mirror the real compiler: `needs_strings` (== "needs the heap/arena") is set
    // for ANY heap-boundary param/return, which `is_any_ptr()` captures (string,
    // list, dict, tuple, closure, AND array) — so array/list tests exercise the
    // production arena `try/finally` placement of the marshalling prelude, not a
    // heap-less shape (bridge review nit, 2026-09-04).
    let needs_strings = exports.iter().any(|e| {
        e.params.iter().any(|(_, ty)| ty.is_any_ptr())
            || e.return_type.as_ref().is_some_and(|ty| ty.is_any_ptr())
    });
    let mut math_imports = BTreeSet::new();
    if needs_pow {
        math_imports.insert("pow".to_string());
    }
    WasmCodegenOutput {
        wasm: vec![0x00], // dummy non-empty
        compiled_functions: exports.iter().map(|e| e.name.clone()).collect(),
        rejected_functions: vec![],
        array_kernels: vec![],
        export_info: exports,
        math_imports,
        crm_routines: BTreeSet::new(),
        needs_strings,
        needs_errors: false,
        needs_dicts: false,
        custom_exceptions: BTreeMap::new(),
        exception_live: Default::default(),
        has_ovf: false,
        certificate: Default::default(),
        exports_rows: vec![],
        exception_rows: vec![],
    }
}

fn make_output_with_imports(
    exports: Vec<WasmExportInfo>,
    math_imports: BTreeSet<String>,
) -> WasmCodegenOutput {
    let needs_strings = exports.iter().any(|e| {
        e.params.iter().any(|(_, ty)| matches!(ty, WasmType::Ptr))
            || matches!(e.return_type, Some(WasmType::Ptr))
    });
    WasmCodegenOutput {
        wasm: vec![0x00],
        compiled_functions: exports.iter().map(|e| e.name.clone()).collect(),
        rejected_functions: vec![],
        array_kernels: vec![],
        export_info: exports,
        math_imports,
        crm_routines: BTreeSet::new(),
        needs_strings,
        needs_errors: false,
        needs_dicts: false,
        custom_exceptions: BTreeMap::new(),
        exception_live: Default::default(),
        has_ovf: false,
        certificate: Default::default(),
        exports_rows: vec![],
        exception_rows: vec![],
    }
}

fn make_output_with_errors(exports: Vec<WasmExportInfo>) -> WasmCodegenOutput {
    let needs_strings = exports.iter().any(|e| {
        e.params.iter().any(|(_, ty)| matches!(ty, WasmType::Ptr))
            || matches!(e.return_type, Some(WasmType::Ptr))
    });
    WasmCodegenOutput {
        wasm: vec![0x00],
        compiled_functions: exports.iter().map(|e| e.name.clone()).collect(),
        rejected_functions: vec![],
        array_kernels: vec![],
        export_info: exports,
        math_imports: BTreeSet::new(),
        crm_routines: BTreeSet::new(),
        needs_strings,
        needs_errors: true,
        needs_dicts: false,
        custom_exceptions: BTreeMap::new(),
        exception_live: Default::default(),
        has_ovf: false,
        certificate: Default::default(),
        exports_rows: vec![],
        exception_rows: vec![],
    }
}

#[test]
fn test_bridge_int_function() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "add".to_string(),
            params: vec![
                ("a".to_string(), WasmType::I64),
                ("b".to_string(), WasmType::I64),
            ],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // Int params accept a BigInt arg as-is (arbitrary-precision value) or
    // coerce a Number via BigInt(Math.trunc(...)).
    // #493a M2 (A4): a non-frozen int param admits an EXACT int only (a BigInt or an integer
    // Number, `__gIsInt`); a float / bool / non-number is a repr mismatch before any conversion,
    // so the conversion never truncates.
    assert!(
        glue.contains("if (!__gIsInt(a)) throw __gReprFault(")
            && glue.contains("if (!__gIsInt(b)) throw __gReprFault("),
        "Int param repr guard: {}",
        glue
    );
    assert!(
        glue.contains("typeof a === \"bigint\" ? a : BigInt(a))")
            && glue.contains("typeof b === \"bigint\" ? b : BigInt(b))")
            && !glue.contains("BigInt(Math.trunc("),
        "Int param conversion: {}",
        glue
    );
    // Int return normalizes the i64 BigInt: Number when safe, BigInt past
    // 2**53 (preserves arbitrary precision — bare Number() would lose it).
    assert!(
        glue.contains("__i64ToJs("),
        "Int return conversion: {}",
        glue
    );
    assert!(
        glue.contains("const __i64ToJs ="),
        "i64 normalizer present: {}",
        glue
    );
}

#[test]
fn test_bridge_float_function() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "square".to_string(),
            params: vec![("x".to_string(), WasmType::F64)],
            return_type: Some(WasmType::F64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // Value-boundary authority (#38/#461/#465): an f64 param accepts the
    // hybrid int's BigInt form via the glue-local __f64Arg (ToNumber at the
    // WASM JS-API boundary THROWS on BigInt) — the SAME rule as the runtime's
    // __reqNum, including the overflow branch: a BigInt beyond double range
    // raises OverflowError, never a silent Infinity. A native Number still
    // passes through untouched, and there is no Math.trunc truncation.
    assert!(
        !glue.contains("Math.trunc"),
        "No Math.trunc for float: {}",
        glue
    );
    // The helper itself must be emitted (mirror of __reqNum's BigInt branch).
    assert!(
        glue.contains("const __f64Arg = (v) => { if (typeof v !== \"bigint\") return v; const n = Number(v); if (Number.isFinite(n)) return n; const e = new Error(\"int too large to convert to float\"); e.name = \"OverflowError\"; throw e; };"),
        "f64 arg authority helper present: {}",
        glue
    );
    // Option B: an f64 result re-enters JS through __f64Box (boxes iff
    // integer-valued, so square(2.0) -> 4.0 keeps float identity; 2.25
    // stays a native Number). Still no Number() truncation wrapping.
    assert!(
        glue.contains("return (__a = { a0: __f64Arg(x) });")
            && glue.contains("(__a) => __wasm.square(__a.a0)")
            && glue.contains("return __f64Box(__r);"),
        "Float return boxed-iff-integer-valued, arg coerced-on-bigint: {}",
        glue
    );
}

#[test]
fn test_bridge_bool_return() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "is_even".to_string(),
            params: vec![("n".to_string(), WasmType::I64)],
            return_type: Some(WasmType::I32),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(glue.contains("Boolean("), "Bool return wrapping: {}", glue);
}

#[test]
fn test_bridge_void_function() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "do_nothing".to_string(),
            params: vec![("x".to_string(), WasmType::I64)],
            return_type: None,
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // Void function â€” should call but NOT have "return __wasm." in the wrapper
    assert!(glue.contains("__wasm.do_nothing("), "Void call: {}", glue);
    assert!(
        !glue.contains("return __wasm.do_nothing"),
        "No return for void wrapper: {}",
        glue
    );
}

#[test]
fn test_bridge_pow_import() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "power".to_string(),
            params: vec![
                ("base".to_string(), WasmType::F64),
                ("exp".to_string(), WasmType::F64),
            ],
            return_type: Some(WasmType::F64),
        }],
        true,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(
        glue.contains("math: { pow: Math.pow }"),
        "Pow import: {}",
        glue
    );
}

#[test]
fn test_bridge_no_pow() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "add".to_string(),
            params: vec![
                ("a".to_string(), WasmType::I64),
                ("b".to_string(), WasmType::I64),
            ],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(!glue.contains("Math.pow"), "No pow import: {}", glue);
    assert!(
        glue.contains("const imports = {};"),
        "Empty imports: {}",
        glue
    );
}

#[test]
fn test_bridge_multiple_functions() {
    let output = make_output(
        vec![
            WasmExportInfo {
                mutates: Vec::new(),
                pos_only: 0,
                array_kernel: false,
                name: "add".to_string(),
                params: vec![
                    ("a".to_string(), WasmType::I64),
                    ("b".to_string(), WasmType::I64),
                ],
                return_type: Some(WasmType::I64),
            },
            WasmExportInfo {
                mutates: Vec::new(),
                pos_only: 0,
                array_kernel: false,
                name: "square".to_string(),
                params: vec![("x".to_string(), WasmType::F64)],
                return_type: Some(WasmType::F64),
            },
        ],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(glue.contains("export function add("), "Has add: {}", glue);
    assert!(
        glue.contains("export function square("),
        "Has square: {}",
        glue
    );
}

#[test]
fn test_bridge_streaming_fallback() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "add".to_string(),
            params: vec![("a".to_string(), WasmType::I64)],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(glue.contains("compileStreaming"), "Has streaming: {}", glue);
    assert!(glue.contains("arrayBuffer"), "Has fallback: {}", glue);
    // Universal loader: detects Node and uses fs.readFile because
    // Node's fetch() can't resolve file: URLs.
    assert!(
        glue.contains("globalThis.process") && glue.contains("node:fs/promises"),
        "Has Node path: {}",
        glue
    );
}

#[test]
fn test_bridge_string_param() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "greet".to_string(),
            params: vec![("name".to_string(), WasmType::Ptr)],
            return_type: Some(WasmType::Ptr),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // String param should use __str_to_wasm()
    assert!(
        glue.contains("__str_to_wasm(name)"),
        "String param conversion: {}",
        glue
    );
    // String return should use __str_from_wasm()
    assert!(
        glue.contains("__str_from_wasm("),
        "String return conversion: {}",
        glue
    );
}

#[test]
fn test_bridge_string_helpers() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "identity".to_string(),
            params: vec![("s".to_string(), WasmType::Ptr)],
            return_type: Some(WasmType::Ptr),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // A.4 R-A4-10..R-A4-12: a str-signature glue embeds the ONE strict codec (str_codec.js): a
    // checked encoder (never a bare TextEncoder substitution) and a FATAL, BOM-keeping decoder
    assert!(
        glue.contains("new TextEncoder()"),
        "Has TextEncoder: {}",
        glue
    );
    assert!(
        glue.contains("new TextDecoder(\"utf-8\", { fatal: true, ignoreBOM: true })"),
        "Has the strict TextDecoder: {}",
        glue
    );
    assert!(
        !glue.contains("new TextDecoder();"),
        "no lenient decoder survives: {}",
        glue
    );
    assert!(
        glue.contains("// <pyths-str-codec:begin>")
            && glue.contains("function __pyStrWellFormed(s)"),
        "Has the codec block: {}",
        glue
    );
    assert!(
        glue.contains("function __str_to_wasm(s)"),
        "Has str_to_wasm: {}",
        glue
    );
    assert!(
        glue.contains("function __str_from_wasm(ptr)"),
        "Has str_from_wasm: {}",
        glue
    );
    // the record is allocated through the module's __alloc (the codec's `ex.__alloc`)
    assert!(glue.contains("ex.__alloc("), "Calls __alloc: {}", glue);
    assert!(glue.contains("__pyStrToRecord(__wasm,"), "{}", glue);
}

#[test]
fn test_bridge_math_imports_object() {
    let mut imports = BTreeSet::new();
    imports.insert("sqrt".to_string());
    imports.insert("sin".to_string());
    imports.insert("pow".to_string());
    let output = make_output_with_imports(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "f".to_string(),
            params: vec![("x".to_string(), WasmType::F64)],
            return_type: Some(WasmType::F64),
        }],
        imports,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // Imports should appear in alphabetical order (BTreeSet)
    assert!(glue.contains("pow: Math.pow"), "pow: {}", glue);
    assert!(glue.contains("sin: Math.sin"), "sin: {}", glue);
    assert!(glue.contains("sqrt: Math.sqrt"), "sqrt: {}", glue);
    // All under math namespace
    assert!(glue.contains("math: {"), "math namespace: {}", glue);
}

#[test]
fn test_bridge_atan2_import() {
    let mut imports = BTreeSet::new();
    imports.insert("atan2".to_string());
    let output = make_output_with_imports(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "a".to_string(),
            params: vec![
                ("y".to_string(), WasmType::F64),
                ("x".to_string(), WasmType::F64),
            ],
            return_type: Some(WasmType::F64),
        }],
        imports,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(glue.contains("atan2: Math.atan2"), "atan2 import: {}", glue);
}

#[test]
fn test_bridge_fabs_maps_to_abs() {
    // PythScribe math.fabs maps to JS Math.abs
    let mut imports = BTreeSet::new();
    imports.insert("fabs".to_string());
    let output = make_output_with_imports(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "a".to_string(),
            params: vec![("x".to_string(), WasmType::F64)],
            return_type: Some(WasmType::F64),
        }],
        imports,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(
        glue.contains("fabs: Math.abs"),
        "fabs maps to abs: {}",
        glue
    );
}

#[test]
fn test_bridge_error_handling() {
    let output = make_output_with_errors(vec![WasmExportInfo {
        mutates: Vec::new(),
        pos_only: 0,
        array_kernel: false,
        name: "may_fail".to_string(),
        params: vec![("x".to_string(), WasmType::I64)],
        return_type: Some(WasmType::I64),
    }]);
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // Has the err-checking helper
    assert!(
        glue.contains("function __check_err()"),
        "Has check_err: {}",
        glue
    );
    // Reads __err_code global
    assert!(
        glue.contains("__wasm.__err_code.value"),
        "Reads err_code: {}",
        glue
    );
    // Has error name table
    assert!(glue.contains("__ERROR_NAMES"), "Has error names: {}", glue);
    assert!(glue.contains("ValueError"), "Has ValueError name: {}", glue);
    assert!(
        glue.contains("ZeroDivisionError"),
        "Has ZeroDivisionError: {}",
        glue
    );
    // Throws a JS Error
    assert!(glue.contains("throw err"), "Throws: {}", glue);
    // Wrapper calls __check_err
    assert!(glue.contains("__check_err()"), "Calls check_err: {}", glue);
}

#[test]
fn test_bridge_custom_exception_names() {
    let mut customs = BTreeMap::new();
    customs.insert("NotFound".to_string(), 100);
    customs.insert("Forbidden".to_string(), 101);
    let output = WasmCodegenOutput {
        wasm: vec![0x00],
        compiled_functions: vec!["f".to_string()],
        rejected_functions: vec![],
        array_kernels: vec![],
        export_info: vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "f".to_string(),
            params: vec![],
            return_type: Some(WasmType::I64),
        }],
        math_imports: BTreeSet::new(),
        crm_routines: BTreeSet::new(),
        needs_strings: false,
        needs_errors: true,
        needs_dicts: false,
        custom_exceptions: customs,
        exception_live: Default::default(),
        has_ovf: false,
        certificate: Default::default(),
        exports_rows: vec![],
        exception_rows: vec![],
    };
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // Custom names should appear in the error name map
    assert!(
        glue.contains("100: \"NotFound\""),
        "NotFound in name map: {}",
        glue
    );
    assert!(
        glue.contains("101: \"Forbidden\""),
        "Forbidden in name map: {}",
        glue
    );
    // Built-ins still present
    assert!(
        glue.contains("'ValueError'"),
        "ValueError still present: {}",
        glue
    );
}

#[test]
fn test_bridge_dict_namespace_emitted() {
    let output = WasmCodegenOutput {
        wasm: vec![0x00],
        compiled_functions: vec!["f".to_string()],
        rejected_functions: vec![],
        array_kernels: vec![],
        export_info: vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "f".to_string(),
            params: vec![],
            return_type: Some(WasmType::I64),
        }],
        math_imports: BTreeSet::new(),
        crm_routines: BTreeSet::new(),
        needs_strings: true, // dicts use string keys
        needs_errors: false,
        custom_exceptions: BTreeMap::new(),
        exception_live: Default::default(),
        needs_dicts: true,
        has_ovf: false,
        certificate: Default::default(),
        exports_rows: vec![],
        exception_rows: vec![],
    };
    let glue = generate_bridge_js(&output, "./t.wasm", None);
    // Dict host namespace present
    assert!(
        glue.contains("__dict_namespace"),
        "host namespace: {}",
        glue
    );
    assert!(glue.contains("__dict_new:"), "dict_new: {}", glue);
    assert!(glue.contains("__dict_set_str:"), "dict_set_str: {}", glue);
    assert!(glue.contains("__dict_get_str:"), "dict_get_str: {}", glue);
    assert!(glue.contains("__dict_has_str:"), "dict_has_str: {}", glue);
    assert!(glue.contains("__dict_len:"), "dict_len: {}", glue);
    // Imports object passes __dict through
    assert!(
        glue.contains("__dict: __dict_namespace"),
        "imports object: {}",
        glue
    );
}

#[test]
fn test_bridge_no_dict_namespace_when_not_needed() {
    let output = WasmCodegenOutput {
        wasm: vec![0x00],
        compiled_functions: vec!["f".to_string()],
        rejected_functions: vec![],
        array_kernels: vec![],
        export_info: vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "f".to_string(),
            params: vec![("a".to_string(), WasmType::I64)],
            return_type: Some(WasmType::I64),
        }],
        math_imports: BTreeSet::new(),
        crm_routines: BTreeSet::new(),
        needs_strings: false,
        needs_errors: false,
        custom_exceptions: BTreeMap::new(),
        exception_live: Default::default(),
        needs_dicts: false,
        has_ovf: false,
        certificate: Default::default(),
        exports_rows: vec![],
        exception_rows: vec![],
    };
    let glue = generate_bridge_js(&output, "./t.wasm", None);
    assert!(!glue.contains("__dict_namespace"), "no dict namespace");
    assert!(!glue.contains("__dict_new"), "no dict_new");
}

#[test]
fn test_bridge_no_error_handling_when_not_needed() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "add".to_string(),
            params: vec![("a".to_string(), WasmType::I64)],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // No error helper when not needed
    // (the shared settleCall body names `__check_err` as its step-4 decoder, reached only when
    // the module exports `__err_code`, i.e. `needs_errors`; the decoder itself is not emitted)
    assert!(
        !glue.contains("function __check_err"),
        "No check_err: {}",
        glue
    );
    assert!(!glue.contains("__ERROR_NAMES"), "No error names: {}", glue);
}

#[test]
fn test_bridge_no_string_helpers_when_not_needed() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "add".to_string(),
            params: vec![
                ("a".to_string(), WasmType::I64),
                ("b".to_string(), WasmType::I64),
            ],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // No string helpers when no string params/returns
    assert!(!glue.contains("TextEncoder"), "No TextEncoder: {}", glue);
    assert!(!glue.contains("__str_to_wasm"), "No str_to_wasm: {}", glue);
    assert!(
        !glue.contains("__str_from_wasm"),
        "No str_from_wasm: {}",
        glue
    );
}

// ============================================================================
// B-031 regression: list-param/return exports must DEFINE the marshalling
// helpers (`__list_to_wasm` / `__list_from_wasm`), not just reference them.
// Before the fix the glue called `__list_to_wasm(...)` with no definition →
// ReferenceError at runtime for every WASM fn taking/returning a list.
// ============================================================================

#[test]
fn test_bridge_defines_list_helpers_for_list_param() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "sum2".to_string(),
            params: vec![("a".to_string(), WasmType::PtrList(Box::new(WasmType::F64)))],
            return_type: Some(WasmType::F64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // The helper must be DEFINED, not merely referenced.
    assert!(
        glue.contains("function __list_to_wasm"),
        "list-param glue must define __list_to_wasm: {}",
        glue
    );
    // The call site passes the element-kind tag derived from the element type.
    assert!(
        glue.contains("__list_to_wasm(a, \"f64\", __isF)"),
        "list-param call site must pass element kind: {}",
        glue
    );
    // The helper allocates via the module's exported __alloc + memory.
    assert!(
        glue.contains("__wasm.__alloc"),
        "helper uses __alloc: {}",
        glue
    );
    assert!(
        glue.contains("__wasm.memory.buffer"),
        "helper uses memory: {}",
        glue
    );
}

#[test]
fn test_bridge_writes_back_list_out_param() {
    // #484: SYMMETRIC marshalling. A mutable list param must be marshalled
    // through a NAMED local and copied BACK on return, so an in-place fill
    // kernel's mutation is visible to the caller (the pre-fix glue dropped it).
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "fill".to_string(),
            params: vec![
                (
                    "out".to_string(),
                    WasmType::PtrList(Box::new(WasmType::I64)),
                ),
                ("n".to_string(), WasmType::I64),
            ],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // The write-back helper must be DEFINED (the ONE authority)...
    assert!(
        glue.contains("function __list_write_back(arr, ptr, kind)"),
        "list-out-param glue must define __list_write_back: {glue}"
    );
    // ...the list arg hoisted to a named local so its pointer survives the call...
    assert!(
        glue.contains("const __wb_arg_0 = __list_to_wasm(out, \"i64\")")
            && glue.contains("return (__a = { a0: __wb_arg_0,")
            && glue.contains("(__a) => __wasm.fill(__a.a0, __a.a1)"),
        "list arg must be hoisted and passed by its local: {glue}"
    );
    // ...and written BACK to the SAME JS array after the call.
    assert!(
        glue.contains("__list_write_back(out, __a.a0, \"i64\")"),
        "list out-param must be written back on return: {glue}"
    );
    // The fixed-capacity contract is enforced LOUDLY (never a silent truncation).
    assert!(
        glue.contains("if (n !== arr.length) throw new Error("),
        "write-back must refuse a length-changing mutation loudly: {glue}"
    );
    // The i32 (bool) branch yields a real boolean for a plain array so the glue
    // matches the JS twin; a TypedArray caller (the low-level channel) gets the
    // type-compatible value instead — so write-back never throws on a valid
    // read-only call made with a BigInt64Array (codex review, 2026-09-04).
    assert!(
        glue.contains("const typed = ArrayBuffer.isView(arr);")
            && glue.contains("if (typed) { for (let i = 0; i < n; i++) arr[i] = view.getBigInt64(base + i * 8, true); }")
            && glue.contains("else { for (let i = 0; i < n; i++) { const v = view.getBigInt64(base + i * 8, true); arr[i] = (v >= -9007199254740991n && v <= 9007199254740991n) ? Number(v) : v; } }")
            && glue.contains("if (typed) { for (let i = 0; i < n; i++) arr[i] = view.getInt32(base + i * 4, true); }")
            && glue.contains("else { for (let i = 0; i < n; i++) arr[i] = view.getInt32(base + i * 4, true) !== 0; }"),
        "write-back must be TypedArray-safe (BigInt for BigInt64Array) and boolean for a plain list[bool]: {glue}"
    );
}

#[test]
fn test_bridge_no_write_back_without_list_param() {
    // Byte-identity guard: a function WITHOUT list params emits NO write-back
    // machinery — the fix is inert for the scalar/str surface.
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "add".to_string(),
            params: vec![
                ("a".to_string(), WasmType::I64),
                ("b".to_string(), WasmType::I64),
            ],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(
        !glue.contains("__list_write_back") && !glue.contains("__wb_arg_"),
        "no-list glue must not emit write-back machinery: {glue}"
    );
}

#[test]
fn test_bridge_defines_list_from_wasm_for_list_return() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "mk".to_string(),
            params: vec![],
            return_type: Some(WasmType::PtrList(Box::new(WasmType::I64))),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(
        glue.contains("function __list_from_wasm"),
        "list-return glue must define __list_from_wasm: {}",
        glue
    );
    assert!(
        glue.contains("__list_from_wasm(") && glue.contains("\"i64\""),
        "list-return call site must pass element kind: {}",
        glue
    );
}

// ============================================================================
// Marshalling-table finding: i64 LIST ELEMENTS must be oob-guarded. DataView
// setBigInt64 silently wraps mod 2**64 (ES ToBigInt64), so before the guard
// `pick([2**63+7])` crossed the boundary as -9223372036854775801 (PoC,
// 2026-08-16) while the SCALAR i64 arg path was already `__i64Oob`-guarded.
// The guard throws RangeError — a boundary marshalling fault, which the #364
// fallback ladder re-runs on the exact JS twin (js+wasm) or fails loud (edge).
// The disposition is pinned as the `list-elem-i64-oob` rows of
// verification/marshalling-table.txt.
// ============================================================================

#[test]
fn list_i64_elements_are_oob_guarded() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "pick".to_string(),
            params: vec![("xs".to_string(), WasmType::PtrList(Box::new(WasmType::I64)))],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // The i64 element write must be range-guarded before setBigInt64...
    // #493a M2: the E.16 element range arm stays IN FRONT of the exact-repr test (never a
    // fallback, never a wrap), and the store converts an exact int only.
    let range = "if (__i64Oob(e)) throw new PythsBoundaryFault('OverflowError: list element exceeds the i64 range of the WASM fast path');";
    // the ONE range predicate covers BOTH carriers (a BigInt AND an integer Number)
    assert!(
        glue.contains("const __i64Oob = (v) => typeof v === \"bigint\" ? (v > 9223372036854775807n || v < -9223372036854775808n) : (typeof v === \"number\" && (v >= 9223372036854775808 || v < -9223372036854775808));"),
        "the i64 range predicate must cover Number carriers: {}",
        glue
    );
    let exact = "if (!__gIsInt(e)) throw __gReprFault(";
    assert!(
        glue.contains(range),
        "i64 list elements must be oob-guarded: {}",
        glue
    );
    assert!(
        glue.find(range).unwrap() < glue.find(exact).expect("the element repr guard"),
        "the range arm must precede the repr guard: {}",
        glue
    );
    assert!(
        glue.contains(
            "view.setBigInt64(base + i * 8, typeof e === 'bigint' ? e : BigInt(e), true);"
        ),
        "i64 element store must convert the guarded exact int: {}",
        glue
    );
    assert!(
        !glue.contains("view.setBigInt64(off, typeof arr[i]")
            && !glue.contains("view.setBigInt64(base + i * 8, typeof arr[i]"),
        "unguarded inline i64 element coercion must be gone: {}",
        glue
    );
}

#[test]
fn test_bridge_no_list_helpers_when_not_needed() {
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "add".to_string(),
            params: vec![
                ("a".to_string(), WasmType::I64),
                ("b".to_string(), WasmType::I64),
            ],
            return_type: Some(WasmType::I64),
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    assert!(
        !glue.contains("__list_to_wasm"),
        "No list helpers when unused: {}",
        glue
    );
    assert!(
        !glue.contains("__list_from_wasm"),
        "No list helpers when unused: {}",
        glue
    );
}

// ---------------------------------------------------------------------------
// M2a-3b: the js+wasm TYPED-ARRAY glue — layout byte-agreement + refusal channel
// ---------------------------------------------------------------------------

/// The typed-array HEADER LAYOUT the glue emits is byte-identical to the SERVER
/// channel `pythscribe/runtime/array_buffer.py` and to the codegen's `PtrArray`
/// load/store (`emit.rs`: `ARRAY_ELEM_OFFSET = 16`, `shape0 @ +8`). This test
/// PINS every offset + dtype tag as an exact string, so ANY layout drift
/// (an offset moved, a tag renumbered) goes RED — the K7 declared-binding
/// discipline extended to the array header (the paired negative control for the
/// layout: the assertions below cannot pass on a shifted header).
#[test]
fn test_bridge_array_header_layout_byte_agreement() {
    use pyths_types::types::ArrayDtype;
    // One export per dtype so every `__ARR_DTYPES` tag/width row is emitted.
    let dtypes = [
        ArrayDtype::Int32,
        ArrayDtype::Int64,
        ArrayDtype::Float32,
        ArrayDtype::Float64,
        ArrayDtype::Uint8,
    ];
    let exports: Vec<WasmExportInfo> = dtypes
        .iter()
        .map(|dt| WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: format!("k_{}", dt.spelling()),
            params: vec![(
                "a".to_string(),
                WasmType::PtrArray {
                    dtype: *dt,
                    ndim: 1,
                },
            )],
            return_type: None,
        })
        .collect();
    let output = make_output(exports, false);
    let glue = generate_bridge_js(&output, "./test.wasm", None);

    // The marshalling helpers must be DEFINED (referenced-but-undefined would be
    // a ReferenceError at runtime — the B-031 class).
    assert!(
        glue.contains("function __array_to_wasm(arr, dtype, ndim)")
            && glue.contains("function __array_write_back(arr, ptr, dtype, ndim)"),
        "array glue must define both marshallers: {glue}"
    );

    // dtype tag codes == `ArrayDtype` declaration order == `array_buffer.DTYPE_TAG`
    // (int32=0, int64=1, float32=2, float64=3, uint8=4) with the correct element
    // widths. The `esize` is bound to `ArrayDtype::size_bytes` (the SINGLE SOURCE
    // the codegen load/store width also derives from) and checked ROW-LOCALLY —
    // this is the shipping-binding of the WIDTH leg of the Lean `.ptrArray`
    // value-exactness (the M2a-4a marshalling row carries only the dtype spelling,
    // not the width; without a row-local size_bytes bind, flipping one dtype's
    // esize to another admitted width — e.g. int32→8 — would slip past a
    // whole-glue `contains("esize: 4")` because float32 also has esize 4. This
    // closes the M2a-4a-review SF-1 gap in-chunk).
    for (dt, ctor, tag) in [
        (ArrayDtype::Int32, "Int32Array", 0),
        (ArrayDtype::Int64, "BigInt64Array", 1),
        (ArrayDtype::Float32, "Float32Array", 2),
        (ArrayDtype::Float64, "Float64Array", 3),
        (ArrayDtype::Uint8, "Uint8Array", 4),
    ] {
        let spelling = dt.spelling();
        let esize = dt.size_bytes(); // the type-system single source of the width
                                     // Extract THIS dtype's `__ARR_DTYPES` row (the line `  <spelling>: { … }`)
                                     // and assert ctor+esize+tag are ALL on it — a wrong width on one dtype is
                                     // caught even when a sibling dtype legitimately shares that width.
        let row = glue
            .lines()
            .find(|l| l.trim_start().starts_with(&format!("{spelling}:")))
            .unwrap_or_else(|| panic!("missing __ARR_DTYPES.{spelling} row: {glue}"));
        assert!(
            row.contains(&format!("ctor: {ctor}"))
                && row.contains(&format!("esize: {esize}"))
                && row.contains(&format!("tag: {tag}")),
            "dtype {spelling} row must bind ctor={ctor} esize={esize} (=size_bytes) tag={tag}: {row}"
        );
    }

    // THE HEADER LAYOUT (16-byte times-8): dtype@0, ndim@4, shape0(rows)@8,
    // shape1(cols; 0 for 1-D)@12, elems@16 (M2b: the M2a `pad` @12 is now
    // shape1). Byte-identical to array_buffer.py `ARRAY_HEADER_BYTES=16` /
    // `shape0 @8` / `shape1 @12` and to emit.rs `ARRAY_ELEM_OFFSET=16` /
    // `ARRAY_COLS_OFFSET=12`. A shift of ANY of these fails this test.
    assert!(
        glue.contains("view.setInt32(ptr, d.tag, true);"),
        "dtype tag @0: {glue}"
    );
    assert!(
        glue.contains("view.setInt32(ptr + 4, ndim, true);"),
        "ndim @4: {glue}"
    );
    assert!(
        glue.contains("view.setInt32(ptr + 8, nrows, true);"),
        "shape0 (rows) @8: {glue}"
    );
    assert!(
        glue.contains("view.setInt32(ptr + 12, ncols, true);"),
        "shape1 (cols) @12: {glue}"
    );
    assert!(
        glue.contains("new d.ctor(__wasm.memory.buffer, ptr + 16, n).set(arr);"),
        "1-D elements @16, bulk .set() copy IN: {glue}"
    );
    // M2b: 2-D lays each row contiguously at ptr+16 + r*ncols*esize (row-major).
    assert!(
        glue.contains(
            "new d.ctor(__wasm.memory.buffer, ptr + 16 + r * ncols * d.esize, ncols).set(arr[r]);"
        ),
        "2-D rows @16 row-major, one bulk .set() per row: {glue}"
    );
    // Allocation goes through THE aligned-allocation rule (W1 #509/#504, `__pyAlloc8` in the
    // embedded settle body): the bump pointer aligned UP to 8, then header+elements rounded to a
    // multiple of 8 (a TypedArray view over WASM memory throws on a misaligned byte offset —
    // requirements B3).
    assert!(
        glue.contains("const ptr = __pyAlloc8(__wasm, 16 + n * d.esize);")
            && glue.contains(
                "function __pyAlloc8(ex, size) {\n  ex.__heap_ptr.value = (ex.__heap_ptr.value + 7) & ~7;\n  return __pyAllocRaw(ex, size, true);\n}"
            )
            // #625: the request crosses only through the checked host allocation (no i32 wrap of the size)
            && glue.contains("function __pyAllocRaw(ex, size, round8) {\n  if (!(size >= 0 && size <= 4294967288)) throw new PythsHeapExhausted();"),
        "alloc aligns the bump pointer, rounds to x8 and returns an 8-aligned base (B3): {glue}"
    );

    // Write-back reads the SAME offsets and re-validates the header (drift guard):
    // tag@0, ndim@4, shape0@8, shape1@12, elems@16 — a corrupted header is
    // refused LOUDLY.
    assert!(
        glue.contains("const tag = view.getInt32(ptr, true);")
            && glue.contains("const hdrNdim = view.getInt32(ptr + 4, true);")
            && glue.contains("const nrows = view.getInt32(ptr + 8, true);")
            && glue.contains("const ncols = view.getInt32(ptr + 12, true);")
            && glue.contains("arr.set(new d.ctor(__wasm.memory.buffer, ptr + 16, nrows));"),
        "write-back must read the header at the same offsets + bulk-copy elems@16: {glue}"
    );
    assert!(
        glue.contains("if (tag !== d.tag) throw new Error(")
            && glue.contains("if (hdrNdim !== ndim) throw new Error(")
            && glue.contains("if (nrows !== arr.length) throw new Error("),
        "write-back must refuse a drifted tag/ndim/length LOUDLY (never a silent misread): {glue}"
    );
}

/// The TOTAL runtime check (requirements B1) is a `PythsBoundaryFault` (a `RangeError`) —
/// a boundary marshalling fault settleCall's step 0 (spine M1; formerly the #364
/// `__isWasmFault` ladder) reroutes to the JS twin, never a silent wrong-width read. This
/// pins the refusal CHANNEL: a wrong-dtype / non-TypedArray / wrong-ndim buffer
/// throws `RangeError` inside `__array_to_wasm` (so a twin-bearing js+wasm target
/// reroutes; a twinless edge target surfaces the loud error). The paired
/// negative control is the assertion that this is a `RangeError` (reroutes), not
/// a silent flat-copy.
#[test]
fn test_bridge_array_mismatch_throws_rangeerror_reroute_channel() {
    use pyths_types::types::ArrayDtype;
    let output = make_output(
        vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "k".to_string(),
            params: vec![(
                "a".to_string(),
                WasmType::PtrArray {
                    dtype: ArrayDtype::Int32,
                    ndim: 1,
                },
            )],
            return_type: None,
        }],
        false,
    );
    let glue = generate_bridge_js(&output, "./test.wasm", None);
    // dtype/width mismatch AND a non-TypedArray both refused via RangeError.
    // The total per-row check compares BOTH constructor and element width
    // (shared by 1-D and each 2-D row via `__arrRowOk`).
    assert!(
        glue.contains("row.constructor === d.ctor && row.BYTES_PER_ELEMENT === d.esize"),
        "the total check (__arrRowOk) must compare BOTH constructor and element width: {glue}"
    );
    assert!(
        glue.contains("throw new PythsBoundaryFault('pythscribe: Array['"),
        "a dtype/width mismatch must throw a PythsBoundaryFault (reroutes to the twin): {glue}"
    );
    // W1 r9 (Codex r8 B3): the glue has a 1-D arm and a 2-D `else` arm only. An ndim outside {1, 2}
    // never reaches a glue (the compiler refuses `Array[T, 3]`; the emitter asserts the literal), so
    // the old runtime ndim refusal was dead code and is gone.
    assert!(
        !glue.contains("Array marshalling supports ndim")
            && !glue.contains("} else if (ndim === 2) {"),
        "the dead ndim arm must not be emitted: {glue}"
    );
    // W1 r9 (Codex r8 B2): a value that is no buffer at all is a repr mismatch (`__gReprFault`: the twin,
    // or CPython's kind, a TypeError, on a twinless target), never the wrong-width boundary fault
    assert!(
        glue.contains(
            "if (!ArrayBuffer.isView(arr)) throw __gReprFault('TypeError: pythscribe: Array['"
        ) && glue.contains(
            "if (!Array.isArray(arr)) throw __gReprFault('TypeError: pythscribe: Array['"
        ),
        "a non-buffer argument must go through __gReprFault: {glue}"
    );
    // The fault predicate that reroutes it must be present in a twin build. Real
    // array kernels are `has_ovf` (they carry int arithmetic), so js+wasm emits
    // the #364 ladder; construct such an output explicitly (make_output defaults
    // has_ovf=false, which suppresses the twin ladder).
    let ovf_output = WasmCodegenOutput {
        wasm: vec![0x00],
        compiled_functions: vec!["k".to_string()],
        rejected_functions: vec![],
        array_kernels: vec![],
        export_info: vec![WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "k".to_string(),
            params: vec![(
                "a".to_string(),
                WasmType::PtrArray {
                    dtype: ArrayDtype::Int32,
                    ndim: 1,
                },
            )],
            return_type: None,
        }],
        math_imports: BTreeSet::new(),
        crm_routines: BTreeSet::new(),
        needs_strings: true,
        needs_errors: false,
        needs_dicts: false,
        custom_exceptions: BTreeMap::new(),
        exception_live: Default::default(),
        has_ovf: true,
        certificate: Default::default(),
        exports_rows: vec![],
        exception_rows: vec![],
    };
    let twin_glue = generate_bridge_js(&ovf_output, "./test.wasm", Some("export function k(a){}"));
    // spine M1: the reroute is settleCall's step 0, whose catch encloses `marshal()` alone and
    // matches exactly `PythsBoundaryFault` (r9 SF4)...
    assert!(
        twin_glue.contains(
            "    if (e instanceof PythsBoundaryFault && fallback) return fallback(); throw e;\n  }"
        ) && twin_glue.contains("  } catch (e0) {\n"),
        "settleCall step 0 must reroute a PythsBoundaryFault to the twin: {twin_glue}"
    );
    // ...and `__array_to_wasm(a,` runs INSIDE the `marshal` closure passed to settleCall, whose
    // fallback is the exact twin `__jsfb.k(a)`, so the reroute is reachable for an array param.
    let marshal = twin_glue
        .split(
            "const __r = settleCall(__wasm, () => {
",
        )
        .nth(1)
        .and_then(|r| r.split("}, (__a) =>").next())
        .unwrap_or("");
    assert!(
        marshal.contains("__array_to_wasm(a,")
            && twin_glue.contains("() => { __twin = true; return __jsfb.k(a); }"),
        "the array marshaller runs inside settleCall's marshal closure with the twin fallback: {twin_glue}"
    );
    assert!(
        !twin_glue.contains("__isWasmFault"),
        "the __isWasmFault ladder is gone: {twin_glue}"
    );
}

// ============================================================================
// #493a M2 (F2, C6/C17): the list marshallers inline two float-repr helpers for speed -- the
// `__list_to_wasm` fast test inlines `__gIsFloatX`'s first disjunct (the exact rule, the subset
// both entries admit), and the `__list_write_back` shadow arm inlines `__f64Box`. This pins each
// inlined copy to the text of the helper it inlines, read from the SAME emitted glue: a copy edited
// on its own (drift) fails here.
// B1 (Fable r1): it also pins the TWO entries of a float-classifying export -- the public export
// passes the host rule `__gIsFloat`, the module-internal `__pyx$<name>` passes the exact rule
// `__gIsFloatX`, both to the ONE body `__pyk$<name>`, whose scalar guard and list marshal use the
// passed classifier -- and `__gIsFloatX` to the runtime authority `__isFloat` (operators.js).
// ============================================================================

fn f64_list_glue() -> String {
    let output = make_output(
        vec![
            WasmExportInfo {
                mutates: Vec::new(),
                pos_only: 0,
                array_kernel: false,
                name: "k".to_string(),
                params: vec![("xs".to_string(), WasmType::PtrList(Box::new(WasmType::F64)))],
                return_type: Some(WasmType::F64),
            },
            WasmExportInfo {
                mutates: Vec::new(),
                pos_only: 0,
                array_kernel: false,
                name: "ks".to_string(),
                params: vec![("x".to_string(), WasmType::F64)],
                return_type: Some(WasmType::F64),
            },
            WasmExportInfo {
                mutates: Vec::new(),
                pos_only: 0,
                array_kernel: false,
                name: "ki".to_string(),
                params: vec![("a".to_string(), WasmType::I64)],
                return_type: Some(WasmType::I64),
            },
        ],
        false,
    );
    generate_bridge_js(&output, "./test.wasm", None)
}

/// The runtime value-boundary authority `__isFloat` (operators.js), read verbatim.
const OPERATORS_JS: &str = include_str!("../../../runtime/src/operators.js");
fn norm_ws(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Rename the JS identifier `from` to `to` (whole-word), so a helper's body over its own parameter
/// can be compared with an inlined copy over the caller's variable.
fn rename_ident(s: &str, from: &str, to: &str) -> String {
    let b = s.as_bytes();
    let is_id = |c: u8| c.is_ascii_alphanumeric() || c == b'_' || c == b'$';
    let mut out = String::new();
    let mut i = 0;
    while i < s.len() {
        if s[i..].starts_with(from)
            && (i == 0 || !is_id(b[i - 1]))
            && (i + from.len() == s.len() || !is_id(b[i + from.len()]))
        {
            out.push_str(to);
            i += from.len();
        } else {
            out.push(s[i..].chars().next().unwrap());
            i += s[i..].chars().next().unwrap().len_utf8();
        }
    }
    out
}

fn between<'a>(s: &'a str, start: &str, end: &str) -> &'a str {
    let a = s
        .find(start)
        .unwrap_or_else(|| panic!("missing {start:?} in glue:\n{s}"))
        + start.len();
    let b = s[a..]
        .find(end)
        .unwrap_or_else(|| panic!("missing {end:?} after {start:?}"))
        + a;
    &s[a..b]
}

fn check_inlined_float_rules(glue: &str) -> Result<(), String> {
    // the authority texts, read from the emitted helper definitions
    // W1 (#580): the host rule's ONE text is `__pyHostIsFloat` in the embedded settle body; the public
    // entry's classifier is exactly that function
    if !glue.contains("const __gIsFloat = (x) => __pyHostIsFloat(x);\n") {
        return Err("__gIsFloat is not the settle body's __pyHostIsFloat".to_string());
    }
    let host = between(
        glue,
        "function __pyHostIsFloat(x) {\n  return ",
        " || (x != null && x.__pyfloat__ === true);",
    );
    let exact = between(
        glue,
        "const __gIsFloatX = (x) => ",
        " || (x != null && x.__pyfloat__ === true);",
    );
    // the exact rule IS the runtime authority (B1: compiled code reaches the glue through it)
    let auth = between(OPERATORS_JS, "const __isFloat = (x) =>", ";\n");
    let gx = between(glue, "const __gIsFloatX = (x) => ", ";\n");
    if norm_ws(auth) != norm_ws(gx) {
        return Err(format!(
            "__gIsFloatX drifted from the runtime authority __isFloat: {gx:?} vs {auth:?}"
        ));
    }
    // the host rule is a different (widened) first disjunct over the same boxed disjunct
    if host == exact {
        return Err(format!(
            "__gIsFloat is not the host widening of __gIsFloatX: {host:?}"
        ));
    }
    let fbox = between(glue, "const __f64Box = (v) => (", " : v);\n");
    let (cond, boxed) = fbox
        .split_once(" ? ")
        .ok_or_else(|| format!("__f64Box is not `(cond ? box : v)`: {fbox}"))?;
    // the inlined copies inside the marshallers
    let to_wasm = between(glue, "function __list_to_wasm(", "\nfunction ");
    let fast = format!(
        "if (!{}) {{ if (!isF(e)) throw",
        rename_ident(exact, "x", "e")
    );
    if !to_wasm.contains(&fast) {
        return Err(format!(
            "__list_to_wasm fast test drifted from __gIsFloatX; expected {fast:?} in:\n{to_wasm}"
        ));
    }
    // the two entries, each from its ONE classifier, and the ONE body using the passed classifier.
    // Pinned as the PROPERTY, not the entry's full text (A.11 #545 put an arity guard in front of the
    // routing call, which a byte pin read as "missing"): each entry is defined exactly once, ENDS in
    // the one routing call with exactly its classifier, and nothing before that call consults a
    // classifier or routes to a body; each classifier is passed to each body exactly once.
    for (entry, body, cls, arg) in [
        ("k", "k", "__gIsFloat", "xs"),
        ("__pyx$k", "k", "__gIsFloatX", "xs"),
        ("ks", "ks", "__gIsFloat", "x"),
        ("__pyx$ks", "ks", "__gIsFloatX", "x"),
    ] {
        let head = format!("export function {entry}({arg}) {{");
        let defs: Vec<&str> = glue.lines().filter(|l| l.starts_with(&head)).collect();
        let [line] = defs[..] else {
            return Err(format!(
                "entry {head:?} missing or duplicated ({} definitions)",
                defs.len()
            ));
        };
        let route = format!("return __pyk${body}({cls}, {arg}); }}");
        let Some(prefix) = line[head.len()..].strip_suffix(route.as_str()) else {
            return Err(format!("entry {entry} does not end in {route:?}: {line:?}"));
        };
        if prefix.contains("__gIsFloat") || prefix.contains("__pyk$") {
            return Err(format!(
                "entry {entry} consults a classifier or a body before its route: {line:?}"
            ));
        }
        if glue.matches(&format!("__pyk${body}({cls}, ")).count() != 1 {
            return Err(format!(
                "classifier {cls} is not passed to __pyk${body} exactly once"
            ));
        }
    }
    if glue.matches("export { ki as __pyx$ki };\n").count() != 1 {
        return Err("the non-float export's internal alias is missing or duplicated".into());
    }
    let body_k = between(glue, "function __pyk$k(__isF, xs) {", "\n}\n");
    let body_ks = between(glue, "function __pyk$ks(__isF, x) {", "\n}\n");
    if !body_k.contains("__list_to_wasm(xs, \"f64\", __isF)")
        || !body_ks.contains("if (!__isF(x)) throw __gReprFault(")
        || body_k.contains("__gIsFloat")
        || body_ks.contains("__gIsFloat")
    {
        return Err(format!(
            "a kernel body does not classify with its entry's __isF:\n{body_k}\n---\n{body_ks}"
        ));
    }
    let wb = between(glue, "function __list_write_back(", "\nfunction ");
    let keep = format!("if (!{cond}) {{ arr[i] = v; continue; }}");
    let fresh = format!("arr[i] = {boxed};\n");
    if !wb.contains(&keep) || !wb.contains(&fresh) {
        return Err(format!(
            "__list_write_back shadow arm drifted from __f64Box; expected {keep:?} and {fresh:?} in:\n{wb}"
        ));
    }
    Ok(())
}

#[test]
fn test_list_marshallers_inline_the_float_repr_authority() {
    let glue = f64_list_glue();
    check_inlined_float_rules(&glue).unwrap();
}

/// Paired control of the entry-routing property: an entry defined TWICE (the float-repr authority
/// reached through two definitions of one export) is RED.
#[test]
fn test_duplicated_float_entry_is_red() {
    let glue = f64_list_glue();
    let line = glue
        .lines()
        .find(|l| l.starts_with("export function k(xs) {"))
        .expect("the public `k` entry")
        .to_string();
    let duplicated = glue.replacen(&line, &format!("{line}\n{line}"), 1);
    let err = check_inlined_float_rules(&duplicated).unwrap_err();
    assert!(err.contains("missing or duplicated"), "{err}");
}

/// Paired control: each inlined copy drifted on its own (the authority untouched) is caught.
#[test]
fn test_inlined_float_rule_drift_is_red() {
    let glue = f64_list_glue();
    let drifts = [
        // the fast test widened to the host rule: the internal (exact) entry would admit an
        // integer Number from compiled code without asking its classifier (B1)
        (
            "if (!(typeof e === \"number\" && !Number.isInteger(e))) {",
            "if (!(typeof e === \"number\")) {",
        ),
        // B1: the internal entry routed to the host rule (compiled `fl(2)` -> 2.0)
        (
            "return __pyk$ks(__gIsFloatX, x);",
            "return __pyk$ks(__gIsFloat, x);",
        ),
        // B1: the public entry routed to the exact rule (a host's `fl(2)` rerouted)
        (
            "return __pyk$k(__gIsFloat, xs);",
            "return __pyk$k(__gIsFloatX, xs);",
        ),
        // B1: the list marshal ignores the entry's classifier
        (
            "__list_to_wasm(xs, \"f64\", __isF)",
            "__list_to_wasm(xs, \"f64\", __gIsFloat)",
        ),
        // B1: the scalar guard ignores the entry's classifier
        ("if (!__isF(x)) throw", "if (!__gIsFloat(x)) throw"),
        // the exact rule drifted from the runtime authority
        (
            "const __gIsFloatX = (x) => (typeof x === \"number\" && !Number.isInteger(x))",
            "const __gIsFloatX = (x) => (typeof x === \"number\" && !Number.isSafeInteger(x))",
        ),
        // the shadow arm's keep test no longer mirrors __f64Box's condition
        (
            "if (!Number.isInteger(v)) { arr[i] = v; continue; }",
            "if (!Number.isSafeInteger(v)) { arr[i] = v; continue; }",
        ),
        // the shadow arm's box no longer mirrors __f64Box's box
        ("arr[i] = new __PyFloatW(v);\n", "arr[i] = new Number(v);\n"),
        // the entry's guard consults the other classifier before routing (a second, hidden route)
        (
            "export function __pyx$k(xs) { if (arguments.length",
            "export function __pyx$k(xs) { if (__gIsFloat(xs)) return 0; if (arguments.length",
        ),
    ];
    for (old, new) in drifts {
        assert_eq!(
            glue.matches(old).count(),
            1,
            "control anchor {old:?} must occur once"
        );
        let drifted = glue.replacen(old, new, 1);
        assert!(
            check_inlined_float_rules(&drifted).is_err(),
            "drift {old:?} -> {new:?} must be RED"
        );
    }
}

/// #493a M2 (F1): the arena `finally` releases this call's write-back shadows.
#[test]
fn test_arena_finally_drops_the_write_back_shadows() {
    let glue = f64_list_glue();
    assert!(glue.contains(
        "function __wbShadowDrop(sp) { for (const p of __wbShadow.keys()) if (p >= sp) __wbShadow.delete(p); }"
    ));
    let fin = between(&glue, "  } finally {\n", "  }\n");
    assert!(
        fin.contains("__wasm.__heap_ptr.value = __sp;")
            && fin.contains("if (__wbShadow.size !== 0) __wbShadowDrop(__sp);"),
        "the arena finally must restore the heap AND drop the shadows: {fin}"
    );
}

/// The positions of each `__wb_arg_<i> = __(list|array)_to_wasm(` marshal line in the glue, in emission order.
fn marshal_order(glue: &str) -> Vec<usize> {
    let mut found: Vec<(usize, usize)> = Vec::new();
    for i in 0..8 {
        for f in ["__list_to_wasm(", "__array_to_wasm("] {
            if let Some(at) = glue.find(&format!("const __wb_arg_{i} = {f}")) {
                found.push((at, i));
            }
        }
    }
    found.sort();
    found.into_iter().map(|(_, i)| i).collect()
}

/// The list and Array params are marshalled in PARAMETER order: a caller hook run while one argument is marshalled
/// (a 2-D row getter, an accessor element) must be seen by every later argument and by no earlier one, as CPython's
/// left-to-right argument evaluation. Every interleaving of list and Array params, both ends.
#[test]
fn test_bridge_marshals_list_and_array_params_in_parameter_order() {
    use pyths_types::types::ArrayDtype;
    let list = || WasmType::PtrList(Box::new(WasmType::F64));
    let arr = |ndim| WasmType::PtrArray {
        dtype: ArrayDtype::Float64,
        ndim,
    };
    let shapes: Vec<Vec<WasmType>> = vec![
        vec![arr(2), list()],
        vec![arr(1), list(), list()],
        vec![list(), arr(1), list()],
        vec![list(), list(), arr(2)],
        vec![arr(2), list(), arr(1), list()],
        vec![list(), WasmType::I64, arr(1), WasmType::F64, list()],
    ];
    for tys in shapes {
        let params: Vec<(String, WasmType)> = tys
            .iter()
            .enumerate()
            .map(|(i, t)| (format!("x{i}"), t.clone()))
            .collect();
        let want: Vec<usize> = tys
            .iter()
            .enumerate()
            .filter(|(_, t)| matches!(t, WasmType::PtrList(_) | WasmType::PtrArray { .. }))
            .map(|(i, _)| i)
            .collect();
        let output = make_output(
            vec![WasmExportInfo {
                mutates: Vec::new(),
                pos_only: 0,
                array_kernel: false,
                name: "k".to_string(),
                params,
                return_type: Some(WasmType::F64),
            }],
            false,
        );
        let glue = generate_bridge_js(&output, "./test.wasm", None);
        assert_eq!(
            marshal_order(&glue),
            want,
            "marshal order for {tys:?}: {glue}"
        );
    }
}

/// The paired control of `test_bridge_marshals_list_and_array_params_in_parameter_order`: the order reader sees an
/// emission that marshals every list before every Array (the pre-fix order) as out of order.
#[test]
fn test_bridge_marshal_order_reader_control_goes_red() {
    let pre_fix = "const __wb_arg_1 = __list_to_wasm(x1, \"f64\", __isF);\n\
                   const __wb_arg_0 = __array_to_wasm(x0, \"float64\", 2);\n";
    assert_eq!(marshal_order(pre_fix), vec![1, 0]);
    assert_ne!(marshal_order(pre_fix), vec![0, 1]);
}

/// #793: the glue's parameter-name metadata marks the positional-only names (a `String` object equals no keyword), and
/// writes the plain literal for an export without one.
#[test]
fn test_bridge_marks_positional_only_names() {
    let glue = |pos_only: usize| {
        let output = make_output(
            vec![WasmExportInfo {
                mutates: Vec::new(),
                pos_only,
                array_kernel: false,
                name: "add".to_string(),
                params: vec![
                    ("a".to_string(), WasmType::I64),
                    ("b".to_string(), WasmType::I64),
                ],
                return_type: Some(WasmType::I64),
            }],
            false,
        );
        generate_bridge_js(&output, "./test.wasm", None)
    };
    assert!(glue(1).contains(".__pyparams__ = [Object(\"a\"), \"b\"];"));
    assert!(glue(0).contains(".__pyparams__ = [\"a\", \"b\"];"));
}

/// The glue of a program, from its source: the count of positional-only parameters is the one of the `def` that was
/// compiled to WebAssembly.
fn glue_of(src: &str) -> (Vec<String>, String) {
    let module = pyths_parser::parse(src).expect("parse");
    let out = pyths_codegen_wasm::codegen_wasm(&module);
    let names = out.export_info.iter().map(|e| e.name.clone()).collect();
    (names, generate_bridge_js(&out, "./test.wasm", None))
}

const LOOP: &str = "\n    s = 0\n    for i in range(a):\n        s += i\n    return s\n";

#[test]
fn a_compiled_def_marks_its_positional_only_names_in_the_glue() {
    for (params, want) in [
        ("a: int, /", "[Object(\"a\")]"),
        ("a: int, /, b: int", "[Object(\"a\"), \"b\"]"),
        ("a: int, b: int, /", "[Object(\"a\"), Object(\"b\")]"),
        ("a: int, b: int", "[\"a\", \"b\"]"),
    ] {
        let (names, glue) = glue_of(&format!("def f({params}) -> int:{LOOP}"));
        assert_eq!(names, ["f"], "{params}: not compiled to WebAssembly");
        assert!(
            glue.contains(&format!(".__pyparams__ = {want};")),
            "{params}:\n{glue}"
        );
    }
}

/// A second `def` of the same name is the function that is exported: its parameters count, not the first one's.
#[test]
fn a_redefined_function_is_marked_by_its_last_def() {
    let first = format!("def f(a: int, /) -> int:{LOOP}");
    let last = format!("def f(a: int, b: int) -> int:{LOOP}");
    let (names, glue) = glue_of(&format!("{first}{last}"));
    assert_eq!(names, ["f"]);
    assert!(glue.contains(".__pyparams__ = [\"a\", \"b\"];"), "{glue}");
    let (_, glue) = glue_of(&format!("{last}{first}"));
    assert!(glue.contains(".__pyparams__ = [Object(\"a\")];"), "{glue}");
}
