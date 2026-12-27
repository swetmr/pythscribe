//! A.4 A4-F (spec 22-10-26-lib-a4-string-subset, plan F.1/F.2, XA4-2): the NUM consumer through #534's ONE splice
//! mechanism, driven on modules the shipped codegen emits. GREEN rows and their paired negative controls:
//!
//! * a formatting str kernel imports exactly `pythscribe:crm.num_format`; the splice removes it, `verify_final`
//!   passes, the module reserves `[0, NUM_END)` (pool / heap above it) and carries the NUM notices; it runs on a
//!   native WASM host (wasmi) and equals CPython's text on the V-A4-10 SPOTs;
//! * controls (each RED at `verify_final`): the map's NUM index pointing elsewhere (b), the CRM-only notices on a
//!   NUM module (c), a heap base below NUM_END (d);
//! * R-A4-57 / V-A4-20: a str kernel that formats nothing (or formats only strs) imports no codec;
//! * R-A4-55: a CORE-MATH kernel's reservation stays `SRE_END` (`reserve_end(["CRM"])`), unchanged by NUM.

use pyths_codegen_wasm::codegen_wasm;
use pyths_codegen_wasm::crm::{self, Blob};

fn compile(src: &str) -> pyths_codegen_wasm::WasmCodegenOutput {
    let m = pyths_parser::parse(src).expect("parse");
    let o = codegen_wasm(&m);
    assert!(!o.wasm.is_empty(), "no WASM: {:?}", o.rejected_functions);
    o
}

fn imports(bytes: &[u8]) -> Vec<(String, String)> {
    let mut out = vec![];
    for p in wasmparser::Parser::new(0).parse_all(bytes) {
        if let Ok(wasmparser::Payload::ImportSection(r)) = p {
            for i in r.into_iter().flatten() {
                out.push((i.module.to_string(), i.name.to_string()));
            }
        }
    }
    out
}

fn custom(bytes: &[u8], name: &str) -> Option<Vec<u8>> {
    for p in wasmparser::Parser::new(0).parse_all(bytes) {
        if let Ok(wasmparser::Payload::CustomSection(c)) = p {
            if c.name() == name {
                return Some(c.data().to_vec());
            }
        }
    }
    None
}

/// Call a `(f64) -> str` / `(i64) -> str` export on wasmi and decode its `[u32 len][bytes]` record.
fn call_str(bytes: &[u8], name: &str, arg: wasmi::Val) -> String {
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, bytes).expect("module");
    let mut store = wasmi::Store::new(&engine, ());
    let linker = wasmi::Linker::<()>::new(&engine);
    let inst = linker
        .instantiate(&mut store, &module)
        .and_then(|p| p.start(&mut store))
        .expect("instantiate with an EMPTY import object");
    let f = inst.get_func(&store, name).expect("export");
    let mut out = [wasmi::Val::I32(0)];
    f.call(&mut store, &[arg], &mut out).expect("call");
    let rec = out[0].i32().unwrap() as usize;
    let mem = inst.get_memory(&store, "memory").expect("memory");
    let data = mem.data(&store);
    let n = u32::from_le_bytes(data[rec..rec + 4].try_into().unwrap()) as usize;
    String::from_utf8(data[rec + 4..rec + 4 + n].to_vec()).expect("strict UTF-8")
}

const FMT: &str = "@wasm\ndef ff(x: float) -> str:\n    return f'{x:.2f}'\n\n@wasm\ndef fr(x: float) -> str:\n    return repr(x)\n\n@wasm\ndef fg(x: float) -> str:\n    return f'{x:,.2f}|{x:.0%}|{x}'\n\n@wasm\ndef fi(n: int) -> str:\n    return '{}<{:05d}>'.format(n, n) + f'{n:#x}'\n";

#[test]
fn a_formatting_kernel_splices_the_num_unit_and_equals_cpython() {
    let o = compile(FMT);
    let pre = imports(&o.wasm);
    assert_eq!(
        pre.iter()
            .filter(|(m, _)| m == crm::PLACEHOLDER_MODULE)
            .collect::<Vec<_>>(),
        vec![&(
            crm::PLACEHOLDER_MODULE.to_string(),
            "num_format".to_string()
        )],
        "{pre:?}"
    );
    let fin = pyths_codegen_wasm::crm::publish(
        &o.wasm,
        pyths_codegen_wasm::crm::Blob::embedded(),
        &Default::default(),
    )
    .unwrap_or_else(|e| panic!("{e}"));
    assert!(fin.imports().is_empty(), "{:?}", fin.imports());
    let b = Blob::embedded();
    let notices = custom(fin.bytes(), crm::NOTICES_SECTION).expect("notices");
    assert_eq!(
        notices,
        b.notices_num.as_bytes(),
        "a NUM-only module carries the NUM notices only"
    );
    let map = String::from_utf8(custom(fin.bytes(), crm::MAP_SECTION).unwrap()).unwrap();
    assert!(map.contains("\"num\":{\"format\":"), "{map}");
    // the V-A4-10 SPOTs on a native host (CPython 3.14.7's texts)
    for (f, x, want) in [
        ("ff", 0.125, "0.12"),
        ("ff", 2.675, "2.67"),
        ("fr", 0.1, "0.1"),
        ("fr", 1e16, "1e+16"),
        ("fr", 1e-5, "1e-05"),
        ("fg", 1234567.891, "1,234,567.89|123456789%|1234567.891"),
        ("fg", 0.5, "0.50|50%|0.5"),
        ("fr", -0.0, "-0.0"),
    ] {
        assert_eq!(
            call_str(fin.bytes(), f, wasmi::Val::F64(x.into())),
            want,
            "{f}({x})"
        );
    }
    assert_eq!(
        call_str(fin.bytes(), "fi", wasmi::Val::I64(-42)),
        "-42<-0042>-0x2a"
    );
}

fn heap_init(bytes: &[u8]) -> i32 {
    for p in wasmparser::Parser::new(0).parse_all(bytes) {
        if let Ok(wasmparser::Payload::GlobalSection(r)) = p {
            let g = r.into_iter().next().unwrap().unwrap();
            if let Ok(wasmparser::Operator::I32Const { value }) =
                g.init_expr.get_operators_reader().read()
            {
                return value;
            }
        }
    }
    panic!("no heap global")
}

#[test]
fn a_num_module_reserves_the_whole_map_and_the_gate_checks_it() {
    let o = compile(FMT);
    let fin = pyths_codegen_wasm::crm::publish(
        &o.wasm,
        pyths_codegen_wasm::crm::Blob::embedded(),
        &Default::default(),
    )
    .unwrap();
    let lay = &Blob::embedded().layout;
    let num_end = lay.reserve_end(["NUM"]);
    assert_eq!(num_end, lay.splice_end);
    assert!(heap_init(fin.bytes()) as u32 >= num_end);
    // R-A4-55: the CORE-MATH reservation is unchanged by the fourth range
    assert_eq!(lay.reserve_end(["CRM"]), lay.ranges[2].end, "SRE_END");
    assert!(lay.reserve_end(["CRM"]) < num_end);
}

/// Rewrite the bytes of one custom section (same length or not) by re-encoding the module.
fn with_custom(bytes: &[u8], name: &str, data: &[u8]) -> Vec<u8> {
    let mut m = wasm_encoder::Module::new();
    for p in wasmparser::Parser::new(0).parse_all(bytes) {
        let p = p.unwrap();
        if let wasmparser::Payload::CustomSection(c) = &p {
            if c.name() == name {
                m.section(&wasm_encoder::CustomSection {
                    name: name.into(),
                    data: data.into(),
                });
                continue;
            }
        }
        if let Some((id, range)) = p.as_section() {
            m.section(&wasm_encoder::RawSection {
                id,
                data: &bytes[range],
            });
        }
    }
    m.finish()
}

#[test]
fn verify_final_is_red_on_a_wrong_num_index_crm_only_notices_and_a_low_heap() {
    let o = compile(FMT);
    let fin = pyths_codegen_wasm::crm::publish(
        &o.wasm,
        pyths_codegen_wasm::crm::Blob::embedded(),
        &Default::default(),
    )
    .unwrap();
    let good = fin.bytes().to_vec();
    crm::verify_final(&good).unwrap_or_else(|p| panic!("sandwich: GREEN first: {p:?}"));
    // (b) the map's NUM entry index moved to another function
    let map = String::from_utf8(custom(&good, crm::MAP_SECTION).unwrap()).unwrap();
    let at = map.find("\"num\":{\"format\":").unwrap() + "\"num\":{\"format\":".len();
    let end = at + map[at..].find('}').unwrap();
    let idx: u32 = map[at..end].parse().unwrap();
    let bad_map = format!("{}{}{}", &map[..at], idx + 1, &map[end..]);
    let p =
        crm::verify_final(&with_custom(&good, crm::MAP_SECTION, bad_map.as_bytes())).unwrap_err();
    assert!(
        p.iter().any(|x| x.contains("NUM entry `num_format`")),
        "{p:?}"
    );
    // (c) the CRM-only notices on a NUM module
    let p = crm::verify_final(&with_custom(
        &good,
        crm::NOTICES_SECTION,
        Blob::embedded().notices.as_bytes(),
    ))
    .unwrap_err();
    assert!(p.iter().any(|x| x.contains("(c)")), "{p:?}");
    // (d) the heap base below NUM_END (inside the reservation): patch the global init LEB in place
    let lay = &Blob::embedded().layout;
    let h = heap_init(&good);
    let mut leb = vec![];
    let mut v = h;
    loop {
        let b = (v & 0x7f) as u8;
        v >>= 7;
        let done = (v == 0 && b & 0x40 == 0) || (v == -1 && b & 0x40 != 0);
        leb.push(if done { b } else { b | 0x80 });
        if done {
            break;
        }
    }
    let low = (lay.reserve_end(["CRM"]) + 8) as i32; // above SRE_END, below NUM_END
    let mut leb2 = vec![];
    let mut v = low;
    for _ in 0..leb.len() {
        leb2.push(((v & 0x7f) as u8) | 0x80);
        v >>= 7;
    }
    *leb2.last_mut().unwrap() &= 0x7f;
    let pos = good
        .windows(leb.len() + 1)
        .position(|w| w[0] == 0x41 && w[1..] == leb[..])
        .expect("the heap init i32.const");
    let mut bad = good.clone();
    bad[pos + 1..pos + 1 + leb.len()].copy_from_slice(&leb2);
    let p = crm::verify_final(&bad).unwrap_err();
    assert!(p.iter().any(|x| x.contains("`__heap_ptr` init")), "{p:?}");
}

#[test]
fn helpers_only_when_used_a_kernel_without_formatting_imports_no_codec() {
    for src in [
        "@wasm\ndef k(sv: str) -> int:\n    return len(sv)\n",
        "@wasm\ndef k(sv: str) -> str:\n    return f'<{sv}>' + str(sv)\n",
        "import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n",
    ] {
        let o = compile(src);
        assert!(
            !imports(&o.wasm).iter().any(|(_, n)| n.starts_with("num_")),
            "{src}: {:?}",
            imports(&o.wasm)
        );
    }
    // the paired positive: one number field brings the codec in
    let o = compile("@wasm\ndef k(sv: str, n: int) -> str:\n    return f'<{sv}{n}>'\n");
    assert!(imports(&o.wasm).iter().any(|(_, n)| n == "num_format"));
}
