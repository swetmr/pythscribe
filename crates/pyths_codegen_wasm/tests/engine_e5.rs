//! Rows and source, the compiler's contract: an ENGINE kernel's `for ... in range(<float>)` raises CPython's
//! TypeError at run time (CPython: `Objects/rangeobject.c::range_from_array` converts every argument with
//! `PyNumber_Index`, a float raises), after evaluating the arguments; an int bound is unchanged; a SCALAR module
//! keeps refusing the construct. A K2 row kernel's `float ** float` over row fields (possible NumPy scalars)
//! stays refused (NumPy's power differs from CPython's where CPython raises). The pip-side tests drive the shipped path; these pin the module itself.

use pyths_codegen_wasm::abi;
use pyths_codegen_wasm::engine::{self, EngineSpec};

fn compile(src: &str, spec: &str) -> Result<Vec<u8>, engine::EngineRefusal> {
    let module = pyths_parser::parse(src).expect("parse");
    let helpers = pyths_parser::parse(&engine::helper_source()).expect("helpers parse");
    let spec = EngineSpec::parse(spec).expect("spec");
    pyths_codegen_wasm::codegen_engine(&module, &helpers, &spec).map(|o| o.wasm)
}

struct Col {
    tag: u32,
    n: u32,
    data: Vec<u8>,
}

fn image(base: u32, col: &Col) -> Vec<u8> {
    let mut buf = vec![0u8; 16 + 48];
    let at = buf.len().div_ceil(8) * 8;
    buf.resize(at, 0);
    buf.extend_from_slice(&col.data);
    let dptr = base + at as u32;
    let w =
        |buf: &mut Vec<u8>, off: usize, v: u32| buf[off..off + 4].copy_from_slice(&v.to_le_bytes());
    w(&mut buf, 0, abi::IN_MAGIC);
    w(&mut buf, 4, col.n);
    w(&mut buf, 8, 1);
    w(&mut buf, 12, 0);
    w(&mut buf, 16, col.tag);
    w(&mut buf, 20, 0);
    w(&mut buf, 24, col.n);
    w(&mut buf, 28, 0);
    w(&mut buf, 32, 0);
    w(&mut buf, 40, dptr);
    w(&mut buf, 44, col.data.len() as u32);
    buf
}

/// (OutRecord.status, .row, .code, the first result value's bits when the status is OK)
fn run(wasm: &[u8], fname: &str, col: &Col) -> (u32, u32, u32, Option<u64>) {
    wasmparser::validate(wasm).expect("the engine module validates");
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
    let base = (alloc.call(&mut store, 4096).unwrap() as u32 + 7) & !7;
    let img = image(base, col);
    let _ = alloc.call(&mut store, img.len() as i32 + 8).unwrap();
    mem.write(&mut store, base as usize, &img).unwrap();
    let out = (alloc.call(&mut store, 104).unwrap() as u32 + 7) & !7;
    mem.write(&mut store, out as usize, &[0u8; 96]).unwrap();
    let batch = inst
        .get_typed_func::<(i32, i32), i32>(&store, &format!("__pyths_batch_{fname}"))
        .expect("batch export");
    batch.call(&mut store, (base as i32, out as i32)).unwrap();
    let mut rec = [0u8; 96];
    mem.read(&store, out as usize, &mut rec).unwrap();
    let u = |o: usize| u32::from_le_bytes(rec[o..o + 4].try_into().unwrap());
    let val = (u(0) == abi::ST_OK).then(|| {
        let mut d = [0u8; 8];
        mem.read(&store, u(48) as usize, &mut d).unwrap();
        u64::from_le_bytes(d)
    });
    (u(0), u(4), u(8), val)
}

fn f64s(v: &[f64]) -> Vec<u8> {
    v.iter().flat_map(|x| x.to_le_bytes()).collect()
}

/// #565: a float `range` bound is the generated `range_float_arg` raise (`PyNumber_Index`'s TypeError)
fn type_error() -> u32 {
    pyths_hir::GenRaise::RangeFloatArg.code() as u32
}

const RANGE_SRC: &str = "\
def stop(x: float) -> float:
    s = 0.0
    for i in range(x):
        s += 1.0
    return s

def start(x: float) -> float:
    s = 0.0
    for i in range(x, 10):
        s += 1.0
    return s

def step(x: float) -> float:
    s = 0.0
    for i in range(0, 10, x):
        s += 1.0
    return s

def guarded(x: float) -> float:
    if x > 1.0:
        return 0.5
    s = 0.0
    for i in range(x):
        s += 1.0
    return s

def counted(x: int) -> float:
    s = 0.0
    for i in range(x):
        s += 1.0
    return s
";

#[test]
fn a_float_range_bound_raises_type_error_in_every_position() {
    let col = Col {
        tag: abi::TAG_FLOAT64,
        n: 1,
        data: f64s(&[0.0]),
    };
    for f in ["stop", "start", "step"] {
        let w = compile(RANGE_SRC, &format!("{f}:float"))
            .unwrap_or_else(|e| panic!("{f}: {}", e.message));
        let (status, row, code, _) = run(&w, f, &col);
        assert_eq!(
            (status, row, code),
            (abi::ST_RAISED, 0, type_error()),
            "{f}"
        );
    }
}

#[test]
fn a_float_range_bound_raises_only_where_the_loop_is_reached() {
    let w = compile(RANGE_SRC, "guarded:float").unwrap();
    let past = Col {
        tag: abi::TAG_FLOAT64,
        n: 1,
        data: f64s(&[2.0]),
    };
    assert_eq!(run(&w, "guarded", &past).3, Some(0.5f64.to_bits()));
    let reached = Col {
        tag: abi::TAG_FLOAT64,
        n: 1,
        data: f64s(&[1.0]),
    };
    assert_eq!(run(&w, "guarded", &reached).0, abi::ST_RAISED);
}

#[test]
fn an_int_range_bound_is_unchanged() {
    let w = compile(RANGE_SRC, "counted:int").unwrap();
    let col = Col {
        tag: abi::TAG_INT64,
        n: 1,
        data: 3i64.to_le_bytes().to_vec(),
    };
    assert_eq!(run(&w, "counted", &col).3, Some(3.0f64.to_bits()));
}

#[test]
fn a_scalar_module_still_refuses_a_float_range_bound() {
    let module = pyths_parser::parse(RANGE_SRC).expect("parse");
    let out = pyths_codegen_wasm::codegen_wasm(&module);
    let refused: Vec<_> = out
        .rejected_functions
        .iter()
        .map(|r| format!("{r:?}"))
        .collect();
    for f in ["stop", "start", "step", "guarded"] {
        assert!(
            refused.iter().any(|r| r.contains(f) && r.contains("C.14")),
            "{f} must stay refused on the scalar lane: {refused:?}"
        );
    }
}

#[test]
fn a_row_kernels_float_power_over_fields_stays_refused() {
    // NumPy's `double_power` (inf / nan + RuntimeWarning) differs from CPython's `float_pow` (which raises) on
    // possible-NumPy row fields: the kernel is refused at compile time, so the default fallback is CPython's answer
    let src = "def k(row) -> float:\n    return (1.0 + row[\"r\"]) ** (-row[\"n\"])\n";
    let e = compile(src, "k@row:row[\"r\"]: float;row[\"n\"]: float").unwrap_err();
    assert!(e.message.contains("NumPy"), "{}", e.message);
}
