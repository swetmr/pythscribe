//! Spine M3 (`plans/PLAN_spine_M3.md`): the ENGINE module compiled and executed in-crate (wasmi), plus the
//! engine compile refusals. The pip-side end-to-end tests (`tests/pythscribe/data_engine/test_m3_*.py`) drive the
//! SHIPPED path (the release `pyths` + wasmtime + pandas / polars); these pin the compiler's own contract.

use pyths_codegen_wasm::abi;
use pyths_codegen_wasm::engine::{self, EngineSpec};

fn compile(src: &str, spec: &str) -> Result<Vec<u8>, engine::EngineRefusal> {
    let module = pyths_parser::parse(src).expect("parse");
    let helpers = pyths_parser::parse(&engine::helper_source()).expect("helpers parse");
    let spec = EngineSpec::parse(spec).expect("spec");
    pyths_codegen_wasm::codegen_engine(&module, &helpers, &spec).map(|o| o.wasm)
}

/// A one-column InBatch (fixed-width or BOOL data, optional validity) + ArgSlots, at `base`.
struct Col {
    tag: u32,
    missing: u32,
    n: u32,
    data: Vec<u8>,
    validity: Option<Vec<u8>>,
}

fn align8(n: usize) -> usize {
    (n + 7) & !7
}

fn image(base: u32, col: &Col, args: &[(u32, [u8; 8])]) -> Vec<u8> {
    let head = 16 + 48 + 16 * args.len();
    let mut buf = vec![0u8; head];
    let put = |buf: &mut Vec<u8>, bytes: &[u8]| -> u32 {
        if bytes.is_empty() {
            return 0;
        }
        let at = align8(buf.len());
        buf.resize(at, 0);
        buf.extend_from_slice(bytes);
        base + at as u32
    };
    let nc = col
        .validity
        .as_ref()
        .map(|v| {
            (0..col.n)
                .filter(|i| v[(*i >> 3) as usize] >> (i & 7) & 1 == 0)
                .count() as u32
        })
        .unwrap_or(0);
    let vptr = match &col.validity {
        Some(v) if nc > 0 => put(&mut buf, v),
        _ => 0,
    };
    let dptr = put(&mut buf, &col.data);
    let w =
        |buf: &mut Vec<u8>, off: usize, v: u32| buf[off..off + 4].copy_from_slice(&v.to_le_bytes());
    w(&mut buf, 0, abi::IN_MAGIC);
    w(&mut buf, 4, col.n);
    w(&mut buf, 8, 1);
    w(&mut buf, 12, args.len() as u32);
    let d = 16;
    w(&mut buf, d, col.tag);
    w(&mut buf, d + 4, col.missing);
    w(&mut buf, d + 8, col.n);
    w(&mut buf, d + 12, nc);
    w(&mut buf, d + 16, vptr);
    w(&mut buf, d + 24, dptr);
    w(&mut buf, d + 28, col.data.len() as u32);
    for (j, (tag, val)) in args.iter().enumerate() {
        let s = 16 + 48 + 16 * j;
        w(&mut buf, s, *tag);
        buf[s + 8..s + 16].copy_from_slice(val);
    }
    buf
}

#[derive(Debug)]
struct Out {
    status: u32,
    row: u32,
    code: u32,
    values: Vec<Option<[u8; 8]>>,
    bools: Vec<Option<bool>>,
}

fn run(wasm: &[u8], fname: &str, col: &Col, args: &[(u32, [u8; 8])]) -> Result<Out, String> {
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, wasm).expect("load");
    let mut store = wasmi::Store::new(&engine, ());
    let linker = <wasmi::Linker<()>>::new(&engine);
    let inst = linker
        .instantiate(&mut store, &module)
        .expect("instantiate")
        .start(&mut store)
        .expect("start");
    let mem = inst.get_memory(&store, "memory").expect("memory");
    let alloc = inst
        .get_typed_func::<i32, i32>(&store, "__alloc")
        .expect("__alloc");
    let base = alloc.call(&mut store, 4096).unwrap() as u32;
    let base = (base + 7) & !7;
    let img = image(base, col, args);
    let _ = alloc.call(&mut store, img.len() as i32 + 8).unwrap();
    mem.write(&mut store, base as usize, &img).unwrap();
    let out = (alloc.call(&mut store, 104).unwrap() as u32 + 7) & !7;
    mem.write(&mut store, out as usize, &[0u8; 96]).unwrap();
    let batch = inst
        .get_typed_func::<(i32, i32), i32>(&store, &format!("__pyths_batch_{fname}"))
        .expect("batch export");
    let ret = batch
        .call(&mut store, (base as i32, out as i32))
        .map_err(|e| e.to_string())?;
    let mut rec = [0u8; 96];
    mem.read(&store, out as usize, &mut rec).unwrap();
    let u = |o: usize| u32::from_le_bytes(rec[o..o + 4].try_into().unwrap());
    let status = u(0);
    assert_eq!(
        ret as u32, status,
        "the export's return equals OutRecord.status"
    );
    let (tag, n, vptr, dptr) = (u(24), u(32), u(40), u(48));
    let mut values = Vec::new();
    let mut bools = Vec::new();
    if status == 0 {
        let mut data = vec![
            0u8;
            if tag == abi::TAG_BOOL {
                (n as usize).div_ceil(8)
            } else {
                8 * n as usize
            }
        ];
        mem.read(&store, dptr as usize, &mut data).unwrap();
        let mut valid = vec![0xffu8; (n as usize).div_ceil(8)];
        if vptr != 0 {
            mem.read(&store, vptr as usize, &mut valid).unwrap();
        }
        for i in 0..n as usize {
            let ok = valid[i >> 3] >> (i & 7) & 1 == 1;
            if tag == abi::TAG_BOOL {
                bools.push(ok.then_some(data[i >> 3] >> (i & 7) & 1 == 1));
            } else {
                values.push(ok.then(|| data[8 * i..8 * i + 8].try_into().unwrap()));
            }
        }
    }
    Ok(Out {
        status,
        row: u(4),
        code: u(8),
        values,
        bools,
    })
}

fn f64s(v: &[f64]) -> Vec<u8> {
    v.iter().flat_map(|x| x.to_le_bytes()).collect()
}
fn i64s(v: &[i64]) -> Vec<u8> {
    v.iter().flat_map(|x| x.to_le_bytes()).collect()
}
fn as_f64(v: &Option<[u8; 8]>) -> Option<f64> {
    v.map(f64::from_le_bytes)
}
fn as_i64(v: &Option<[u8; 8]>) -> Option<i64> {
    v.map(i64::from_le_bytes)
}

const SRC: &str = "\
def dbl(x: float) -> float:
    return x * 2.0

def kind(x: float | None) -> int:
    return 2 if x is None else (1 if x != x else 0)

def sq(x: int) -> int:
    return x * x

def g(x: int) -> int | None:
    return None if x < 0 else x

def scale(x: int, k: int) -> int:
    return x * k

def pos(x: float) -> bool:
    return x > 1.0

def plain_is_none(x: float) -> int:
    return -1 if x is None else 1
";

#[test]
fn a_float_kernel_maps_every_row_in_one_call() {
    let w = compile(SRC, "dbl:float").unwrap();
    let col = Col {
        tag: abi::TAG_FLOAT64,
        missing: 0,
        n: 3,
        data: f64s(&[1.5, -0.0, f64::NAN]),
        validity: None,
    };
    let o = run(&w, "dbl", &col, &[]).unwrap();
    assert_eq!(o.status, 0);
    let v: Vec<f64> = o.values.iter().map(|x| as_f64(x).unwrap()).collect();
    assert_eq!(v[0], 3.0);
    assert!(v[1] == 0.0 && v[1].is_sign_negative());
    assert!(v[2].is_nan());
}

#[test]
fn the_optional_slot_observes_none_and_the_nan_value() {
    let w = compile(SRC, "kind:float | None").unwrap();
    let col = Col {
        tag: abi::TAG_FLOAT64,
        missing: abi::MISSING_AS_NONE,
        n: 3,
        data: f64s(&[1.5, 0.0, f64::NAN]),
        validity: Some(vec![0b101]),
    };
    let o = run(&w, "kind", &col, &[]).unwrap();
    assert_eq!(o.status, 0);
    assert_eq!(
        o.values.iter().map(as_i64).collect::<Vec<_>>(),
        vec![Some(0), Some(2), Some(1)]
    );
}

#[test]
fn an_int64_overflow_is_refused_naming_the_row_and_its_in_range_twin_is_not() {
    let w = compile(SRC, "sq:int").unwrap();
    let bad = Col {
        tag: abi::TAG_INT64,
        missing: 0,
        n: 2,
        data: i64s(&[3, 3_037_000_500]),
        validity: None,
    };
    let o = run(&w, "sq", &bad, &[]).unwrap();
    assert_eq!((o.status, o.row, o.code), (abi::ST_REFUSED_OUTPUT, 1, 2));
    let ok = Col {
        tag: abi::TAG_INT64,
        missing: 0,
        n: 2,
        data: i64s(&[3, 3_037_000_499]),
        validity: None,
    };
    let o = run(&w, "sq", &ok, &[]).unwrap();
    assert_eq!(
        o.values.iter().map(as_i64).collect::<Vec<_>>(),
        vec![Some(9), Some(3_037_000_499i64 * 3_037_000_499)]
    );
}

#[test]
fn narrow_ints_widen_exactly_and_a_uint64_past_2_63_is_refused() {
    let w = compile(SRC, "sq:int").unwrap();
    let c8 = Col {
        tag: abi::TAG_INT8,
        missing: 0,
        n: 2,
        data: vec![3, 0xfc],
        validity: None,
    }; // 3, -4
    assert_eq!(
        run(&w, "sq", &c8, &[])
            .unwrap()
            .values
            .iter()
            .map(as_i64)
            .collect::<Vec<_>>(),
        vec![Some(9), Some(16)]
    );
    let u8c = Col {
        tag: abi::TAG_UINT8,
        missing: 0,
        n: 1,
        data: vec![255],
        validity: None,
    };
    assert_eq!(
        run(&w, "sq", &u8c, &[])
            .unwrap()
            .values
            .iter()
            .map(as_i64)
            .collect::<Vec<_>>(),
        vec![Some(65025)]
    );
    let u64c = Col {
        tag: abi::TAG_UINT64,
        missing: 0,
        n: 2,
        data: i64s(&[2, i64::MIN]),
        validity: None,
    };
    let o = run(&w, "sq", &u64c, &[]).unwrap();
    assert_eq!((o.status, o.row, o.code), (abi::ST_REFUSED_OP, 1, 4));
}

#[test]
fn an_optional_return_writes_validity_zero_and_a_skipped_row_is_not_called() {
    let w = compile(SRC, "g:int").unwrap();
    let c = Col {
        tag: abi::TAG_INT64,
        missing: 0,
        n: 3,
        data: i64s(&[-1, 5, 7]),
        validity: Some(vec![0b011]),
    };
    let o = run(&w, "g", &c, &[]).unwrap();
    assert_eq!(
        o.values.iter().map(as_i64).collect::<Vec<_>>(),
        vec![None, Some(5), None]
    );
}

#[test]
fn constants_cross_as_arg_slots() {
    let w = compile(SRC, "scale:int;int").unwrap();
    let c = Col {
        tag: abi::TAG_INT64,
        missing: 0,
        n: 2,
        data: i64s(&[2, -3]),
        validity: None,
    };
    let o = run(&w, "scale", &c, &[(abi::TAG_INT64, 10i64.to_le_bytes())]).unwrap();
    assert_eq!(
        o.values.iter().map(as_i64).collect::<Vec<_>>(),
        vec![Some(20), Some(-30)]
    );
    // a constant slot of the wrong tag is refused INTERNAL (the host never trusted)
    let o = run(&w, "scale", &c, &[(abi::TAG_FLOAT64, 1.0f64.to_le_bytes())]).unwrap();
    assert_eq!(
        (o.status, o.code),
        (abi::ST_INTERNAL, abi::INTERNAL_BAD_ARG_SLOT)
    );
}

#[test]
fn a_bool_result_is_bit_packed() {
    let w = compile(SRC, "pos:float").unwrap();
    let c = Col {
        tag: abi::TAG_FLOAT64,
        missing: 0,
        n: 3,
        data: f64s(&[0.5, 2.0, f64::NAN]),
        validity: None,
    };
    assert_eq!(
        run(&w, "pos", &c, &[]).unwrap().bools,
        vec![Some(false), Some(true), Some(false)]
    );
}

#[test]
fn is_none_on_a_plain_lane_is_cpythons_false() {
    let w = compile(SRC, "plain_is_none:float").unwrap();
    let c = Col {
        tag: abi::TAG_FLOAT64,
        missing: 0,
        n: 1,
        data: f64s(&[1.0]),
        validity: None,
    };
    assert_eq!(
        run(&w, "plain_is_none", &c, &[])
            .unwrap()
            .values
            .iter()
            .map(as_i64)
            .collect::<Vec<_>>(),
        vec![Some(1)]
    );
}

#[test]
fn a_wrong_lane_tag_or_header_is_internal_never_a_value() {
    let w = compile(SRC, "dbl:float").unwrap();
    let c = Col {
        tag: abi::TAG_INT64,
        missing: 0,
        n: 1,
        data: i64s(&[1]),
        validity: None,
    };
    let o = run(&w, "dbl", &c, &[]).unwrap();
    assert_eq!(
        (o.status, o.code),
        (abi::ST_INTERNAL, abi::INTERNAL_BAD_TYPE_TAG)
    );
    // a None missing kind on a plain float lane: the host bound the wrong lane
    let c = Col {
        tag: abi::TAG_FLOAT64,
        missing: abi::MISSING_AS_NONE,
        n: 1,
        data: f64s(&[1.0]),
        validity: Some(vec![0]),
    };
    let o = run(&w, "dbl", &c, &[]).unwrap();
    assert_eq!(
        (o.status, o.code),
        (abi::ST_INTERNAL, abi::INTERNAL_BAD_MISSING_KIND)
    );
}

#[test]
fn the_engine_section_carries_arrow_layout_and_the_batch_row() {
    let w = compile(SRC, "kind:float | None").unwrap();
    let secs = abi::read_abi_sections(&w);
    assert_eq!(secs.len(), 1);
    let v: serde_json::Value = serde_json::from_slice(&secs[0]).unwrap();
    assert_eq!(v["arrow_layout"], abi::ARROW_LAYOUT_VERSION);
    let rows = v["exports"].as_array().unwrap();
    // a slot lane: only the batch entry is exported (no scalar export of an Optional lane)
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0]["name"], "__pyths_batch_kind");
    assert_eq!(rows[0]["kind"], "batch");
    assert_eq!(rows[0]["params"], serde_json::json!(["float | None"]));
    assert_eq!(rows[0]["returns"], "int");
    // a plain-lane module also exports the target as a scalar row
    let w = compile(SRC, "dbl:float").unwrap();
    let v: serde_json::Value = serde_json::from_slice(&abi::read_abi_sections(&w)[0]).unwrap();
    let names: Vec<&str> = v["exports"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| r["name"].as_str().unwrap())
        .collect();
    assert_eq!(names, vec!["dbl", "__pyths_batch_dbl"]);
    // and a scalar (non-engine) module of the same source never carries the field
    let m = pyths_parser::parse(SRC).unwrap();
    let scalar = pyths_codegen_wasm::codegen_wasm(&m).wasm;
    let v: serde_json::Value = serde_json::from_slice(&abi::read_abi_sections(&scalar)[0]).unwrap();
    assert!(v.get("arrow_layout").is_none());
}

#[test]
fn the_engine_module_imports_nothing_and_validates_under_the_allowlist() {
    let w = compile(SRC, "sq:int").unwrap();
    engine::check_engine_module(&w).unwrap();
}

#[test]
fn every_admitted_lane_spelling_round_trips_and_the_grammar_is_closed() {
    for s in [
        "int",
        "float",
        "bool",
        "int | None",
        "float | None",
        "bool | None",
        "bool | NA",
        // A.4 A4-E (R-A4-20): the str lanes (`| nan` is a str lane's slot only)
        "str",
        "str | None",
        "str | nan",
        "str | NA",
    ] {
        assert_eq!(engine::Lane::parse(s).unwrap().spelling(), s);
    }
    for bad in [
        "int | str",
        "Optional[int]",
        "float | None | NA",
        "",
        "float | nan",
        "int | nan",
        "bool | nan",
        "str | None | NA",
        "str|nan|None",
        "bytes",
    ] {
        assert!(engine::Lane::parse(bad).is_err(), "{bad}");
    }
}

fn reason(src: &str, spec: &str) -> &'static str {
    compile(src, spec).expect_err("must be refused").reason
}

/// The maths functions whose CPython result is fixed by IEEE 754 or integer arithmetic compile to an engine module
/// (which imports nothing); their values are judged against CPython by the generated sweep
/// (`tests/pythscribe/data_engine/test_engine_math_sweep.py`).
#[test]
fn the_exact_maths_functions_compile_to_an_import_free_module() {
    for (body, ret) in [
        ("math.sqrt(x)", "float"),
        ("math.fabs(x)", "float"),
        ("math.floor(x)", "int"),
        ("math.ceil(x)", "int"),
        ("math.trunc(x)", "int"),
        ("round(x)", "int"),
        ("math.isfinite(x)", "bool"),
        ("math.isinf(x)", "bool"),
        ("math.copysign(x, -1.0)", "float"),
        ("min(x, 1.0)", "float"),
        ("max(x, 1.0, 2.0)", "float"),
        ("min(max(x, 0.0), 1.0)", "float"),
    ] {
        let src = format!("import math\ndef f(x: float) -> {ret}:\n    return {body}\n");
        let w = compile(&src, "f:float").unwrap_or_else(|e| panic!("{body}: {}", e.message));
        engine::check_engine_module(&w).unwrap_or_else(|e| panic!("{body}: {}", e.message));
    }
}

/// The functions CPython computes with the C library compile to an engine module with the correctly rounded
/// routine LINKED IN: the published module imports nothing, passes the routines' publish gate (so its heap and
/// its data start above the region the routines use) and carries their notices. The batch buffers the host
/// allocates through `__alloc` therefore lie above that region. A kernel that calls no routine keeps the layout
/// without the region. Values against CPython and MPFR: the generated sweep.
#[test]
fn the_correctly_rounded_routines_are_linked_into_the_engine_module() {
    use pyths_codegen_wasm::crm;
    let reserve = crm::Blob::embedded().layout.reserve_end(["CRM"]);
    for (body, routine) in [
        ("math.exp(x)", "exp"),
        ("math.log(x)", "log"),
        ("math.log2(x)", "log2"),
        ("math.log10(x)", "log10"),
        ("math.sin(x)", "sin"),
        ("math.cos(x)", "cos"),
        ("math.tan(x)", "tan"),
        ("math.asin(x)", "asin"),
        ("math.acos(x)", "acos"),
        ("math.atan(x)", "atan"),
        ("math.atan2(x, 2.0)", "atan2"),
        ("math.pow(x, 1.5)", "pow"),
        ("x ** 1.5", "pow"),
        ("x ** 2", "pow"),
        ("pow(x, 0.5)", "pow"),
        ("2 ** x", "pow"),
    ] {
        let src = format!("import math\ndef f(x: float) -> float:\n    return {body}\n");
        let w = compile(&src, "f:float").unwrap_or_else(|e| panic!("{body}: {}", e.message));
        engine::check_engine_module(&w).unwrap_or_else(|e| panic!("{body}: {}", e.message));
        let fin = crm::verify_final(&w).unwrap_or_else(|p| panic!("{body}: {p:?}"));
        assert!(fin.math_imports().is_empty(), "{body}");
        let text = String::from_utf8_lossy(&w);
        assert!(
            text.contains(crm::NOTICES_SECTION),
            "{body}: the notices section"
        );
        assert!(text.contains(crm::MAP_SECTION), "{body}: the routine map");
        assert!(
            text.contains(&format!("cr_{routine}")) || text.contains(routine),
            "{body}"
        );
        // the first host allocation is above the routines' region
        let engine = wasmi::Engine::default();
        let module = wasmi::Module::new(&engine, &w[..]).expect("load");
        let mut store = wasmi::Store::new(&engine, ());
        let inst = <wasmi::Linker<()>>::new(&engine)
            .instantiate(&mut store, &module)
            .expect("an engine module instantiates with no import")
            .start(&mut store)
            .expect("start");
        let alloc = inst.get_typed_func::<i32, i32>(&store, "__alloc").unwrap();
        let first = alloc.call(&mut store, 64).unwrap() as u32;
        assert!(
            first >= reserve,
            "{body}: __alloc gave {first}, below {reserve}"
        );
    }
    // the control: a kernel without a routine has no such region, and an int `**` never links `pow`
    for (src, spec) in [
        (
            "def f(x: float) -> float:\n    return x * 2.0 + 1.0\n",
            "f:float",
        ),
        ("def f(x: int) -> int:\n    return x ** 3\n", "f:int"),
        (
            "def f(x: int, y: int) -> int:\n    return x ** y\n",
            "f:int;int",
        ),
    ] {
        let w = compile(src, spec).unwrap_or_else(|e| panic!("{src}: {}", e.message));
        let text = String::from_utf8_lossy(&w);
        assert!(!text.contains(crm::MAP_SECTION), "{src}: nothing is linked");
        // E2.1: every engine module is published through `crm::publish` with the ownership marker appended BEFORE
        // the gate (the CLI writes these bytes unchanged), so the marker is inside even when nothing is linked
        assert!(
            pyths_codegen_wasm::optimize::has_generated_marker(&w),
            "{src}"
        );
        assert!(pyths_codegen_wasm::crm::verify_final(&w).is_ok(), "{src}");
        assert!(w.len() < 8192, "{src}: {} bytes", w.len());
    }
}

/// The ownership marker is INSIDE the bytes the publish gate saw: appending it again (what the CLI does before it
/// writes the file) changes nothing, so the file on disk is the verified module byte for byte.
#[test]
fn engine_marker_is_inside_the_linked_module() {
    use pyths_codegen_wasm::{crm, optimize};
    let src = "import math\ndef f(x: float) -> float:\n    return math.exp(x)\n";
    let w = compile(src, "f:float").unwrap();
    assert!(optimize::has_generated_marker(&w));
    let mut again = w.clone();
    optimize::append_generated_marker(&mut again);
    assert_eq!(again, w);
    crm::verify_final(&again).unwrap_or_else(|p| panic!("{p:?}"));
}

/// The linked routines compute inside the batch entry: `math.exp` over a column, the range error at its row, and
/// a float `**` with CPython's `ZeroDivisionError` and the complex-result refusal (channel R, reason 1).
#[test]
fn a_linked_kernel_runs_and_raises_at_the_failing_row() {
    let col = |v: &[f64]| Col {
        tag: abi::TAG_FLOAT64,
        missing: abi::MISSING_NONE_POSSIBLE,
        n: v.len() as u32,
        data: f64s(v),
        validity: None,
    };
    let exp = "import math\ndef f(x: float) -> float:\n    return math.exp(x)\n";
    let w = compile(exp, "f:float").unwrap();
    let o = run(&w, "f", &col(&[0.0, 1.0, -745.2, 709.0]), &[]).unwrap();
    let v: Vec<f64> = o.values.iter().map(|x| as_f64(x).unwrap()).collect();
    assert_eq!(v[0].to_bits(), 1.0f64.to_bits());
    assert_eq!(v[1].to_bits(), std::f64::consts::E.to_bits());
    assert_eq!(v[2].to_bits(), 0.0f64.to_bits());
    assert_eq!(v[3].to_bits(), 8.218407461554972e307f64.to_bits());
    let o = run(&w, "f", &col(&[1.0, 710.0, 2.0]), &[]).unwrap();
    assert_eq!((o.status, o.row), (abi::ST_RAISED, 1)); // OverflowError at row 1
    let pow = "def f(x: float) -> float:\n    return x ** -0.5\n";
    let w = compile(pow, "f:float").unwrap();
    let o = run(&w, "f", &col(&[4.0, 0.25]), &[]).unwrap();
    let v: Vec<f64> = o.values.iter().map(|x| as_f64(x).unwrap()).collect();
    assert_eq!(v, vec![0.5, 2.0]);
    let o = run(&w, "f", &col(&[4.0, 0.0]), &[]).unwrap();
    assert_eq!((o.status, o.row), (abi::ST_RAISED, 1)); // ZeroDivisionError
    let trap = run(&w, "f", &col(&[-4.0]), &[]);
    assert!(
        trap.is_err(),
        "a complex result traps after setting the refusal reason: {:?}",
        trap.map(|o| o.status)
    );
}

#[test]
fn the_closed_world_refuses_with_stable_reasons() {
    for (body, ret) in [
        ("math.hypot(x, 1.0)", "float"),
        // the host C library decides `fmod`'s NaN result: refused, it runs on CPython (every operand class)
        ("math.fmod(x, 2.0)", "float"),
        ("math.fmod(x, 2)", "float"),
        ("math.fmod(1, x)", "float"),
        ("round(x, 2)", "float"),
        ("min(x, 1)", "float"),
        ("max(x)", "float"),
        ("math.copysign(x, True)", "float"),
        ("math.pow(x, True)", "float"),
        ("math.atan2(True, x)", "float"),
        ("x ** True", "float"),
    ] {
        let src = format!("import math\ndef f(x: float) -> {ret}:\n    return {body}\n");
        assert_eq!(reason(&src, "f:float"), "engine-op-not-admitted", "{body}");
    }
    // a function that binds `math` locally never reads the math module through it
    let local_math =
        "import math\ndef f(x: float) -> float:\n    math = x\n    return math.sqrt(x)\n";
    assert_eq!(reason(local_math, "f:float"), "binding-not-modelled");
    // the three-argument `pow` is outside the numeric subset altogether (the admission refuses it)
    let pow3 = "def f(x: int) -> int:\n    return pow(x, 2, 7)\n";
    assert_eq!(reason(pow3, "f:int"), "kernel-not-compilable");
    // an int to a negative int literal is a float in CPython: no row (the message gives the rewrite)
    for neg in ["x ** -2", "x ** (-2)", "pow(x, -2)"] {
        let src = format!("def f(x: int) -> int:\n    return {neg}\n");
        assert_eq!(reason(&src, "f:int"), "engine-op-not-admitted", "{neg}");
        // annotated with CPython's result type, the return rule refuses first (the lowering's type is int)
        let src = format!("def f(x: int) -> float:\n    return {neg}\n");
        assert_eq!(reason(&src, "f:int"), "kernel-not-compilable", "{neg}");
    }
    let slot_arg = "def h(v: float) -> float:\n    return v\n\ndef f(x: float | None) -> float:\n    return h(x)\n";
    assert_eq!(reason(slot_arg, "f:float | None"), "binding-not-modelled");
    let rebind = "def f(x: float | None) -> float:\n    x = 1.0\n    return x\n";
    assert_eq!(reason(rebind, "f:float | None"), "binding-not-modelled");
    let no_ret = "def f(x: float):\n    return x\n";
    assert_eq!(reason(no_ret, "f:float"), "kernel-not-compilable");
    let union = "def f(x: float) -> int | float:\n    return x\n";
    assert_eq!(reason(union, "f:float"), "kernel-not-compilable");
    let reserved =
        "def __pyths_x(v: int) -> int:\n    return v\n\ndef f(x: int) -> int:\n    return x\n";
    assert_eq!(reason(reserved, "f:int"), "kernel-not-compilable");
    let arity = "def f(x: int, y: int) -> int:\n    return x\n";
    assert_eq!(reason(arity, "f:int"), "binding-not-modelled");
    // IC-3b: an annotation-mismatched return is refused (D2: never a coercion)
    let i2f = "def f(x: int) -> float:\n    return x\n";
    assert_eq!(reason(i2f, "f:int"), "kernel-not-compilable");
}

#[test]
fn the_slot_desugar_admits_the_modelled_uses() {
    let ok = "\
import math
def f(x: float | None) -> float | None:
    if x is None:
        return None
    if not x:
        return 0.0
    if x == 2.0:
        return -2.0
    if math.isnan(x):
        return 1.0
    return float(x) + abs(x) * 2.0
";
    let w = compile(ok, "f:float | None").unwrap();
    let col = Col {
        tag: abi::TAG_FLOAT64,
        missing: abi::MISSING_AS_NONE,
        n: 5,
        data: f64s(&[0.0, 0.0, 2.0, f64::NAN, 3.0]),
        validity: Some(vec![0b11101]),
    };
    let o = run(&w, "f", &col, &[]).unwrap();
    let v: Vec<Option<f64>> = o.values.iter().map(as_f64).collect();
    assert_eq!(v[0], Some(0.0));
    assert_eq!(v[1], None); // the None row returns None (validity 0)
    assert_eq!(v[2], Some(-2.0));
    assert_eq!(v[3], Some(1.0));
    assert_eq!(v[4], Some(9.0));
}

#[test]
fn a_none_slot_in_arithmetic_raises_typeerror_and_an_na_slot_refuses() {
    let src = "def f(x: bool | None) -> int:\n    return x + 1\n";
    let w = compile(src, "f:bool | None").unwrap();
    let c = Col {
        tag: abi::TAG_BOOL,
        missing: abi::MISSING_AS_NONE,
        n: 2,
        data: vec![0b01],
        validity: Some(vec![0b01]),
    };
    let o = run(&w, "f", &c, &[]).unwrap();
    // TypeError, as the engine helper's generated code (#565: CPython's class, a value-dependent message), never
    // the class code 2 of a user `raise TypeError`
    assert_eq!(
        (o.status, o.row, o.code),
        (
            abi::ST_RAISED,
            1,
            pyths_hir::GenRaise::EngineMissingType.code() as u32
        )
    );
    let w = compile(src, "f:bool | NA").unwrap();
    let c = Col {
        tag: abi::TAG_BOOL,
        missing: abi::MISSING_AS_PD_NA,
        n: 2,
        data: vec![0b01],
        validity: Some(vec![0b01]),
    };
    let e = run(&w, "f", &c, &[]).expect_err("a pd.NA operation traps on channel R");
    assert!(e.to_lowercase().contains("unreachable"), "{e}");
}

#[test]
fn int_floordiv_and_mod_by_zero_raise_zerodivisionerror_on_the_scalar_path_too() {
    // V-A3-7 found the i64.div_s / i64.rem_s trap; the shared lowering now raises through the raise primitive
    let src = "def fd(x: int, y: int) -> int:\n    return x // y\n\ndef md(x: int, y: int) -> int:\n    return x % y\n";
    let m = pyths_parser::parse(src).unwrap();
    let w = pyths_codegen_wasm::codegen_wasm(&m).wasm;
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, &w[..]).unwrap();
    let mut store = wasmi::Store::new(&engine, ());
    let inst = <wasmi::Linker<()>>::new(&engine)
        .instantiate(&mut store, &module)
        .unwrap()
        .start(&mut store)
        .unwrap();
    for name in ["fd", "md"] {
        let f = inst
            .get_typed_func::<(i64, i64), i64>(&store, name)
            .unwrap();
        f.call(&mut store, (7, 0))
            .expect("no trap: the zero divisor raises");
        let code = match inst.get_global(&store, "__err_code").unwrap().get(&store) {
            wasmi::Val::I32(v) => v,
            _ => unreachable!(),
        };
        // #565: the generated `int_divmod_zero` raise (`l_divmod` / `l_mod`: "division by zero")
        assert_eq!(
            code,
            pyths_hir::GenRaise::IntDivmodZero.code(),
            "{name}: ZeroDivisionError"
        );
    }
}

#[test]
fn a_kernel_docstring_is_not_part_of_the_kernel() {
    let src = "def f(x: float) -> float:\n    \"\"\"doc\"\"\"\n    return x + 1.0\n";
    compile(src, "f:float").expect("a leading docstring is inert");
}
