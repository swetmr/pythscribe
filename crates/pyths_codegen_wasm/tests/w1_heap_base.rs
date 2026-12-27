//! W1 (#509/#504, plans/PLAN_W1.md Root A): the emitted heap base is 8-aligned on EVERY arm by construction.
//!
//! Generated: string-pool lengths 0..=16 (a pooled `raise ValueError("<n chars>")`) x the module arms that own a
//! heap: a scalar list kernel (the v0.2.9 arm that started the heap right after the 4-byte sentinel + the pool),
//! a list kernel that also splices a CORE-MATH routine (`pool_base != 0`), and two list params (the host lays a
//! second buffer after the first). Each module's initial `__heap_ptr` must be a multiple of 8 and at or above
//! the end of its highest active data segment (the heap never overlaps the pool). The paired control is the
//! shipped-path mutant `heap_base_unaligned` (`tests/pythscribe/test_w1_heap_alignment.py`, C-A1).
use pyths_codegen_wasm::codegen_wasm;

fn compile_wasm(source: &str) -> Vec<u8> {
    let module = pyths_parser::parse(source).expect("parse");
    let output = codegen_wasm(&module);
    assert!(
        !output.wasm.is_empty(),
        "no WASM: {:?}",
        output.rejected_functions
    );
    pyths_codegen_wasm::crm::finalize(&output.wasm).expect("splice")
}

/// `(initial __heap_ptr, end of the highest active data segment)`.
fn heap_and_data_end(bytes: &[u8]) -> (u32, u32) {
    use wasmparser::{DataKind, ExternalKind, Operator, Parser, Payload};
    let const_of = |e: &wasmparser::ConstExpr| -> u32 {
        match e.get_operators_reader().read().expect("a const expression") {
            Operator::I32Const { value } => value as u32,
            op => panic!("not an i32.const: {op:?}"),
        }
    };
    let (mut global, mut inits, mut end) = (None, Vec::new(), 0u32);
    for p in Parser::new(0).parse_all(bytes) {
        match p.expect("a valid module") {
            Payload::ExportSection(r) => {
                for e in r {
                    let e = e.unwrap();
                    if e.name == "__heap_ptr" && e.kind == ExternalKind::Global {
                        global = Some(e.index as usize);
                    }
                }
            }
            Payload::GlobalSection(r) => {
                for g in r {
                    let g = g.unwrap();
                    inits.push(match g.ty.content_type {
                        wasmparser::ValType::I32 => Some(const_of(&g.init_expr)),
                        _ => None,
                    });
                }
            }
            Payload::DataSection(r) => {
                for d in r {
                    let d = d.unwrap();
                    if let DataKind::Active { offset_expr, .. } = d.kind {
                        end = end.max(const_of(&offset_expr) + d.data.len() as u32);
                    }
                }
            }
            _ => {}
        }
    }
    let heap = inits[global.expect("an exported __heap_ptr")].expect("an i32 global");
    (heap, end)
}

fn guard(n: usize) -> String {
    if n == 0 {
        String::new()
    } else {
        format!(
            "    if flag < 0:\n        raise ValueError(\"{}\")\n",
            "x".repeat(n)
        )
    }
}

fn arms(n: usize) -> Vec<(&'static str, String)> {
    let g = guard(n);
    vec![
        (
            "scalar list kernel",
            format!("def k(xs: list[int], flag: int) -> int:\n{g}    return xs[0]\n"),
        ),
        (
            "two list params",
            format!(
                "def k(a: list[bool], b: list[float], flag: int) -> float:\n{g}    return b[0] + len(a)\n"
            ),
        ),
        (
            "CORE-MATH splice",
            format!(
                "import math\n\ndef k(xs: list[float], flag: int) -> float:\n{g}    return math.exp(xs[0])\n"
            ),
        ),
    ]
}

#[test]
fn w1_heap_base_is_8_aligned_and_above_the_pool_for_every_pool_length() {
    let mut bases = std::collections::BTreeSet::new();
    let mut rows = 0;
    for n in 0..=16 {
        for (arm, src) in arms(n) {
            let wasm = compile_wasm(&src);
            wasmparser::validate(&wasm).expect("valid");
            let (heap, end) = heap_and_data_end(&wasm);
            assert_eq!(
                heap % 8,
                0,
                "{arm}, pool {n}: heap base {heap} is not 8-aligned (data end {end})"
            );
            assert!(
                heap >= end,
                "{arm}, pool {n}: heap base {heap} overlaps the data (end {end})"
            );
            if arm != "CORE-MATH splice" {
                // the heap follows the data section directly (the splice arm follows its reserved region)
                assert!(
                    heap - end < 8,
                    "{arm}, pool {n}: heap base {heap} wastes >= 8 B past the data end {end}"
                );
            }
            bases.insert(heap);
            rows += 1;
        }
    }
    assert_eq!(rows, 17 * 3);
    // anti-vacuity: the generator really moves the base across several values
    assert!(bases.len() >= 4, "{bases:?}");
}
