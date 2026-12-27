//! Sweep 5 (round 5) mutant rows: behaviour the earlier suites did not pin.
//!
//! * every public bridge entry point carries a LIVE custom exception row's set (`__PY_EXC_LIVE`), the custom
//!   rows and the error machinery into its glue (a module with `alias = E` makes `E`'s row live);
//! * the empty output (no function admitted) claims no `__ovf` / error machinery and keeps every array kernel;
//! * a CORE-MATH raw entry starts from `STACK_TOP` even when the stack pointer was left lowered (a trap);
//! * an engine batch entry run after a raising batch reports no stale error code / message, and its
//!   OutRecord's message points at the message BYTES (past the `[len:i32]` prefix).

use std::collections::{BTreeMap, BTreeSet};

use pyths_codegen_wasm::abi;
use pyths_codegen_wasm::bridge::BridgeTarget;
use pyths_codegen_wasm::crm::{self, Blob, Options};
use pyths_codegen_wasm::engine::{self, EngineSpec};
use pyths_codegen_wasm::{
    codegen_wasm, generate_bridge_for_target, generate_bridge_for_target_final, generate_bridge_js,
    generate_bridge_js_with_sites, WasmCodegenOutput,
};

fn compile(src: &str) -> WasmCodegenOutput {
    let m = pyths_parser::parse(src).expect("parse");
    codegen_wasm(&m)
}

// ───────────── the bridge entry points carry the live set, the custom rows and the error machinery ─────────────

/// `alias = E` loads `E` outside a raise operand: `E`'s row is live; `F` is closed.
const LIVE_SRC: &str = "\
class E(Exception):
    pass

class F(Exception):
    pass

alias = E

def f(x: int) -> int:
    if x < 0:
        raise E(\"neg\")
    if x > 100:
        raise F(\"big\")
    return x
";

/// The kernel an earlier compiler wrote for a function that raises a class of its module (the glue still decodes it).
fn live_output() -> WasmCodegenOutput {
    let m = pyths_parser::parse(LIVE_SRC).expect("parse");
    let o = pyths_codegen_wasm::codegen_wasm_from(
        &m,
        pyths_hir::analyze_module_with_faults(
            &m,
            pyths_hir::AdmissionFaults {
                own_exc_unchecked: true,
                ..Default::default()
            },
        ),
    );
    assert_eq!(o.compiled_functions, vec!["f".to_string()]);
    assert!(o.needs_errors);
    let want: BTreeMap<String, i32> = [("E".to_string(), 100), ("F".to_string(), 101)].into();
    assert_eq!(o.custom_exceptions, want);
    let live: BTreeSet<String> = ["E".to_string()].into();
    assert_eq!(o.exception_live, live, "`alias = E` makes E's row live");
    o
}

/// The glue of a module whose `E` row (code 100) is live and `F` row (101) closed.
fn assert_live_glue(entry: &str, glue: &str) {
    for want in [
        // the live set, baked as the section rows carry it
        "const __PY_EXC_LIVE = { __proto__: null, 100: true };\n",
        // the custom rows: the expected (code, name) pairs and the section reader
        "const __PY_EXC_NAMES = { __proto__: null, 100: \"E\", 101: \"F\" };\n",
        "  __pyExcRows(got);\n",
        // the error machinery: the code -> class table with the custom classes, and the checker
        "  100: \"E\",\n",
        "  101: \"F\",\n",
        "function __check_err() {\n",
        "if (row.live) err.pyLive = true;",
    ] {
        assert!(
            glue.contains(want),
            "{entry}: the glue lacks {want:?}\n----\n{glue}"
        );
    }
}

#[test]
fn every_bridge_entry_point_carries_the_live_rows_and_the_error_machinery() {
    let o = live_output();
    assert_live_glue(
        "generate_bridge_js",
        &generate_bridge_js(&o, "./m.wasm", None),
    );
    let (glue, _) =
        generate_bridge_js_with_sites(&o, &o.math_imports, "./m.wasm", None).expect("glue");
    assert_live_glue("generate_bridge_js_with_sites", &glue);
    let fin = crm::verify_final(&crm::finalize(&o.wasm).expect("finalize")).expect("verify");
    for target in [
        BridgeTarget::Browser,
        BridgeTarget::CloudflareWorkers,
        BridgeTarget::Wasi,
        BridgeTarget::Deno,
    ] {
        assert_live_glue(
            &format!("generate_bridge_for_target({target:?})"),
            &generate_bridge_for_target(target, "./m.wasm", &o),
        );
        assert_live_glue(
            &format!("generate_bridge_for_target_final({target:?})"),
            &generate_bridge_for_target_final(target, "./m.wasm", &o, &fin).expect("glue"),
        );
    }
}

/// The bridge module's own entry points, given the output's fields directly.
#[test]
fn the_bridge_module_entry_points_carry_the_live_rows() {
    let o = live_output();
    let glue = pyths_codegen_wasm::bridge::generate_bridge(
        "./m.wasm",
        &o.export_info,
        &o.math_imports,
        o.needs_strings,
        o.needs_errors,
        &o.custom_exceptions,
        &o.exception_live,
        o.needs_dicts,
        o.has_ovf,
        None,
    );
    assert_live_glue("bridge::generate_bridge", &glue);
    let glue = pyths_codegen_wasm::bridge::generate_bridge_for_target(
        BridgeTarget::Deno,
        "./m.wasm",
        &[],
        &o.export_info,
        &o.math_imports,
        o.needs_strings,
        o.needs_errors,
        &o.custom_exceptions,
        &o.exception_live,
        o.needs_dicts,
        o.has_ovf,
        None,
    );
    assert_live_glue("bridge::generate_bridge_for_target", &glue);
}

// ───────────── the empty output (no function admitted) ─────────────

/// The one function is an array kernel (with a `raise`) that admission refuses: nothing is compiled.
const EMPTY_SRC: &str = "\
def k(a: Array[float64, 1], n: int) -> float:
    if n < 0:
        raise ValueError(\"x\")
    return sum(a)
";

#[test]
fn the_empty_output_claims_no_machinery_and_keeps_its_array_kernels() {
    let o = compile(EMPTY_SRC);
    assert!(o.wasm.is_empty(), "nothing admitted: no module");
    assert!(o.compiled_functions.is_empty());
    assert_eq!(o.rejected_functions.len(), 1, "{:?}", o.rejected_functions);
    assert_eq!(o.rejected_functions[0].0, "k");
    // the CLI's refusal stub covers rejected ∩ array kernels: the refused kernel must be named
    assert_eq!(o.array_kernels, vec!["k".to_string()]);
    // no compiled function raises, and there is no module exporting `__ovf`
    assert!(!o.needs_errors, "no compiled function uses raise/try");
    assert!(!o.has_ovf, "an empty module exports no `__ovf` flag");
    assert!(o.custom_exceptions.is_empty() && o.exception_live.is_empty());
    let glue = generate_bridge_js(&o, "./m.wasm", None);
    assert!(
        !glue.contains("function __check_err() {"),
        "the empty module's glue carries no error-code table\n{glue}"
    );
}

// ───────────── the CORE-MATH raw entry resets the stack pointer ─────────────

#[test]
fn a_raw_entry_starts_from_stack_top_after_a_trap_left_sp_lowered() {
    let o = compile("import math\n\ndef k(x: float) -> float:\n    return math.sin(x)\n");
    assert!(!o.wasm.is_empty(), "{:?}", o.rejected_functions);
    let fin = crm::finalize_with(
        &o.wasm,
        Blob::embedded(),
        &Options {
            export_raw: vec!["sin".into()],
            export_sp: true,
            ..Default::default()
        },
    )
    .expect("finalize");
    let top = Blob::embedded().layout.stack_top as i32;
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, &fin[..]).expect("load");
    let mut store = wasmi::Store::new(&engine, ());
    let inst = <wasmi::Linker<()>>::new(&engine)
        .instantiate(&mut store, &module)
        .expect("instantiate")
        .start(&mut store)
        .expect("start");
    let sp_global = inst.get_global(&store, "__crm_sp").expect("__crm_sp");
    let sp = |store: &wasmi::Store<()>| match sp_global.get(store) {
        wasmi::Val::I32(v) => v,
        other => panic!("{other:?}"),
    };
    let raw = inst
        .get_typed_func::<f64, f64>(&store, "__crm_sin")
        .expect("raw entry");
    assert_eq!(sp(&store), top, "the stack global starts at STACK_TOP");
    let want = raw.call(&mut store, 0.5).unwrap();
    assert_eq!(sp(&store), top);
    // a trap that unwinds out of a routine that lowered `sp` leaves it lowered (a routine restores it only on
    // its normal return): the next raw call must start from STACK_TOP again, not from the leftover frame
    for lowered in [top - 16, top - 256, top - 4096] {
        sp_global.set(&mut store, wasmi::Val::I32(lowered)).unwrap();
        let got = raw.call(&mut store, 0.5).unwrap();
        assert_eq!(got.to_bits(), want.to_bits());
        assert_eq!(
            sp(&store),
            top,
            "the raw entry resets `__crm_sp` to STACK_TOP (left at {lowered})"
        );
    }
}

// ───────────── the engine batch entry resets the error globals and points at the message bytes ─────────────

const BATCH_SRC: &str = "\
def f(x: int) -> int:
    if x > 5:
        raise ValueError(\"big\")
    if x < 0:
        raise ValueError
    return x
";

struct Batch {
    store: wasmi::Store<()>,
    inst: wasmi::Instance,
}

#[derive(Debug)]
struct Rec {
    status: u32,
    row: u32,
    code: u32,
    msg: Option<Vec<u8>>,
    values: Vec<i64>,
}

impl Batch {
    fn new() -> Batch {
        let module = pyths_parser::parse(BATCH_SRC).expect("parse");
        let helpers = pyths_parser::parse(&engine::helper_source()).expect("helpers parse");
        let spec = EngineSpec::parse("f:int").expect("spec");
        let wasm = pyths_codegen_wasm::codegen_engine(&module, &helpers, &spec)
            .expect("engine compile")
            .wasm;
        let engine = wasmi::Engine::default();
        let m = wasmi::Module::new(&engine, &wasm[..]).expect("load");
        let mut store = wasmi::Store::new(&engine, ());
        let inst = <wasmi::Linker<()>>::new(&engine)
            .instantiate(&mut store, &m)
            .expect("instantiate")
            .start(&mut store)
            .expect("start");
        assert!(
            inst.get_global(&store, "__err_msg").is_some(),
            "the module carries the message channel"
        );
        Batch { store, inst }
    }

    /// One `__pyths_batch_f` call over an int64 column, on THIS instance (state persists across calls).
    fn run(&mut self, rows: &[i64]) -> Rec {
        let store = &mut self.store;
        let mem = self.inst.get_memory(&*store, "memory").expect("memory");
        let alloc = self
            .inst
            .get_typed_func::<i32, i32>(&*store, "__alloc")
            .expect("__alloc");
        let data: Vec<u8> = rows.iter().flat_map(|x| x.to_le_bytes()).collect();
        // InBatch header (16) + one column descriptor (48), then the data (8-aligned)
        let base = (alloc
            .call(&mut *store, 64 + data.len() as i32 + 16)
            .unwrap() as u32
            + 7)
            & !7;
        let mut img = vec![0u8; 64];
        let w =
            |b: &mut Vec<u8>, off: usize, v: u32| b[off..off + 4].copy_from_slice(&v.to_le_bytes());
        w(&mut img, 0, abi::IN_MAGIC);
        w(&mut img, 4, rows.len() as u32);
        w(&mut img, 8, 1);
        w(&mut img, 12, 0);
        w(&mut img, 16, abi::TAG_INT64);
        w(&mut img, 20, abi::MISSING_NONE_POSSIBLE);
        w(&mut img, 24, rows.len() as u32);
        w(&mut img, 28, 0);
        w(&mut img, 32, 0);
        w(&mut img, 40, base + 64);
        w(&mut img, 44, data.len() as u32);
        img.extend_from_slice(&data);
        mem.write(&mut *store, base as usize, &img).unwrap();
        let out = (alloc.call(&mut *store, 104).unwrap() as u32 + 7) & !7;
        mem.write(&mut *store, out as usize, &[0u8; 96]).unwrap();
        let batch = self
            .inst
            .get_typed_func::<(i32, i32), i32>(&*store, "__pyths_batch_f")
            .expect("batch export");
        let ret = batch.call(&mut *store, (base as i32, out as i32)).unwrap();
        let mut rec = [0u8; 96];
        mem.read(&*store, out as usize, &mut rec).unwrap();
        let u = |o: u32| u32::from_le_bytes(rec[o as usize..o as usize + 4].try_into().unwrap());
        let status = u(abi::OUT_STATUS);
        assert_eq!(ret as u32, status);
        let (mp, ml) = (u(abi::OUT_MSG), u(abi::OUT_MSG_LEN));
        let msg = (mp != 0).then(|| {
            let mut b = vec![0u8; ml as usize];
            mem.read(&*store, mp as usize, &mut b).unwrap();
            b
        });
        let mut values = vec![];
        if status == abi::ST_OK {
            let (n, dptr) = (u(32), u(48));
            let mut d = vec![0u8; 8 * n as usize];
            mem.read(&*store, dptr as usize, &mut d).unwrap();
            values = d
                .chunks(8)
                .map(|c| i64::from_le_bytes(c.try_into().unwrap()))
                .collect();
        }
        Rec {
            status,
            row: u(abi::OUT_ROW),
            code: u(abi::OUT_CODE),
            msg,
            values,
        }
    }
}

const VALUE_ERROR: u32 = 1;

#[test]
fn a_raise_reports_the_message_bytes_at_out_msg() {
    let mut b = Batch::new();
    let r = b.run(&[1, 7, 2]);
    assert_eq!((r.status, r.row, r.code), (abi::ST_RAISED, 1, VALUE_ERROR));
    assert_eq!(
        r.msg.as_deref(),
        Some(&b"big"[..]),
        "OUT_MSG points at the message's UTF-8 bytes, OUT_MSG_LEN is their length"
    );
}

#[test]
fn a_batch_after_a_raising_batch_reports_no_stale_error_code() {
    let mut b = Batch::new();
    let r = b.run(&[7]);
    assert_eq!((r.status, r.code), (abi::ST_RAISED, VALUE_ERROR));
    // the same instance, a batch where no row raises: the previous call's `__err_code` must not raise row 0
    let r = b.run(&[1, 2, 3]);
    assert_eq!(
        (r.status, r.code, r.msg, r.values),
        (abi::ST_OK, 0, None, vec![1, 2, 3])
    );
}

#[test]
fn a_bare_raise_after_a_message_raise_reports_no_stale_message() {
    let mut b = Batch::new();
    let r = b.run(&[7]);
    assert_eq!(r.msg.as_deref(), Some(&b"big"[..]));
    // `raise ValueError` sets no message: the previous call's `__err_msg` must not surface on this record
    let r = b.run(&[0, -1]);
    assert_eq!(
        (r.status, r.row, r.code, r.msg),
        (abi::ST_RAISED, 1, VALUE_ERROR, None)
    );
}

// ───────────── element cells and str kernels run under wasmi (CPython 3.14 / NumPy 2 values) ─────────────

use pyths_hir::GenRaise;

/// One kernel argument at the boundary.
enum KArg<'a> {
    /// a `str` (`[u32 len][UTF-8 bytes]`)
    S(&'a str),
    I(i64),
    /// a 1-D array: the pip dtype tag, the element bytes, the length (the ×8 header the marshaller writes)
    Arr(i32, Vec<u8>, i32),
}

fn u8_arr(v: &[u8]) -> KArg<'static> {
    KArg::Arr(4, v.to_vec(), v.len() as i32)
}

fn i64_arr(v: &[i64]) -> KArg<'static> {
    KArg::Arr(
        1,
        v.iter().flat_map(|x| x.to_le_bytes()).collect(),
        v.len() as i32,
    )
}

fn f64_arr(v: &[f64]) -> KArg<'static> {
    KArg::Arr(
        3,
        v.iter().flat_map(|x| x.to_le_bytes()).collect(),
        v.len() as i32,
    )
}

/// The observable outcome of one call.
#[derive(Debug, PartialEq)]
enum KOut {
    I(i64),
    F(f64),
    S(String),
    /// (the `__err_code`, the `__err_msg` text)
    Raise(i32, Option<String>),
    Refuse(i32),
    Trap,
}

/// `out` is `site`'s raise: its code, and its CPython message when the site sets one at run time (an
/// element cell carries its message in the glue's table, not in `__err_msg`).
#[track_caller]
fn assert_raises(out: KOut, site: GenRaise) {
    match out {
        KOut::Raise(code, msg) => {
            assert_eq!(code, site.code(), "{site:?}'s code (got message {msg:?})");
            if let Some(m) = msg {
                assert_eq!(Some(m.as_str()), site.message(), "{site:?}'s message");
            }
        }
        other => panic!("expected {site:?} ({}), got {other:?}", site.class()),
    }
}

/// Compile `src` (asserting `name` is admitted), then call `name(args)` on a FRESH instance; `str_ret` reads
/// the i32 result as a `[len][bytes]` record.
fn call_kernel(src: &str, name: &str, args: &[KArg], str_ret: bool) -> KOut {
    let o = compile(src);
    assert!(
        o.compiled_functions.iter().any(|f| f == name),
        "`{name}` must be admitted: {:?}",
        o.rejected_functions
    );
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, &o.wasm[..]).expect("valid module");
    let mut store = wasmi::Store::new(&engine, ());
    let mut linker = <wasmi::Linker<()>>::new(&engine);
    // every placeholder import traps: these kernels never call one
    for imp in module.imports() {
        if let wasmi::ExternType::Func(ft) = imp.ty() {
            let f = wasmi::Func::new(&mut store, ft.clone(), |_, _, _| {
                Err(wasmi::Error::new("placeholder called"))
            });
            linker.define(imp.module(), imp.name(), f).unwrap();
        }
    }
    let inst = linker
        .instantiate(&mut store, &module)
        .expect("instantiate")
        .start(&mut store)
        .expect("start");
    let mem = inst.get_memory(&store, "memory").expect("memory");
    let alloc = inst
        .get_typed_func::<i32, i32>(&store, "__alloc")
        .expect("__alloc");
    let mut vals = Vec::new();
    for a in args {
        match a {
            KArg::S(t) => {
                let p = alloc.call(&mut store, t.len() as i32 + 8).unwrap();
                let mut rec = (t.len() as u32).to_le_bytes().to_vec();
                rec.extend_from_slice(t.as_bytes());
                mem.write(&mut store, p as usize, &rec).unwrap();
                vals.push(wasmi::Val::I32(p));
            }
            KArg::I(v) => vals.push(wasmi::Val::I64(*v)),
            KArg::Arr(tag, bytes, n) => {
                let size = (16 + bytes.len() as i32 + 7) & !7;
                let p = alloc.call(&mut store, size).unwrap();
                let mut img = Vec::new();
                for w in [*tag, 1, *n, 0] {
                    img.extend_from_slice(&w.to_le_bytes());
                }
                img.extend_from_slice(bytes);
                mem.write(&mut store, p as usize, &img).unwrap();
                vals.push(wasmi::Val::I32(p));
            }
        }
    }
    let f = inst.get_func(&store, name).expect("export");
    let mut res = vec![match f.ty(&store).results().first() {
        Some(wasmi::core::ValType::I64) => wasmi::Val::I64(0),
        Some(wasmi::core::ValType::F64) => wasmi::Val::F64(wasmi::core::F64::from_float(0.0)),
        _ => wasmi::Val::I32(0),
    }];
    let r = f.call(&mut store, &vals, &mut res);
    let g = |store: &wasmi::Store<()>, n: &str| {
        inst.get_global(store, n)
            .and_then(|g| g.get(store).i32())
            .unwrap_or(0)
    };
    let read_rec = |store: &wasmi::Store<()>, p: i32| {
        let mut n = [0u8; 4];
        mem.read(store, p as usize, &mut n).unwrap();
        let mut b = vec![0u8; u32::from_le_bytes(n) as usize];
        mem.read(store, p as usize + 4, &mut b).unwrap();
        String::from_utf8(b).expect("UTF-8")
    };
    let (refuse, code) = (g(&store, "__refuse"), g(&store, "__err_code"));
    if refuse != 0 {
        KOut::Refuse(refuse)
    } else if r.is_err() {
        KOut::Trap
    } else if code != 0 {
        let mp = g(&store, "__err_msg");
        KOut::Raise(code, (mp != 0).then(|| read_rec(&store, mp)))
    } else {
        match &res[0] {
            wasmi::Val::I64(v) => KOut::I(*v),
            wasmi::Val::F64(x) => KOut::F(x.to_float()),
            wasmi::Val::I32(p) if str_ret => KOut::S(read_rec(&store, *p)),
            wasmi::Val::I32(b) => KOut::I(*b as i64),
            other => panic!("{other:?}"),
        }
    }
}

#[test]
fn a_weak_int_into_uint8_accepts_255_and_raises_just_past_it() {
    // NumPy 2 (NEP 50): `np.uint8(0) + 255` is `np.uint8(255)`; `np.uint8(0) + 256` raises
    // `OverflowError: Python integer 256 out of bounds for uint8`
    let src = "def f(a: Array[uint8, 1], n: int) -> int:\n    return a[0] + n\n";
    let run = |n| call_kernel(src, "f", &[u8_arr(&[0]), KArg::I(n)], false);
    assert_eq!(run(255), KOut::I(255));
    assert_eq!(run(254), KOut::I(254));
    assert!(
        matches!(run(256), KOut::Raise(c, _) if c == GenRaise::NpIntRange.code()),
        "256 is out of bounds for uint8"
    );
}

#[test]
fn an_int_array_to_a_negative_power_raises_and_to_zero_does_not() {
    // NumPy: `np.int64(3) ** 0` is 1, `** 1` is 3; `np.int64(3) ** -1` raises
    // `ValueError: Integers to negative integer powers are not allowed.`
    let src = "def p(a: Array[int64, 1], n: int) -> int:\n    return a[0] ** n\n";
    let run = |n| call_kernel(src, "p", &[i64_arr(&[3]), KArg::I(n)], false);
    assert_eq!(run(0), KOut::I(1));
    assert_eq!(run(1), KOut::I(3));
    assert_eq!(GenRaise::NpNegIntPow.class(), "ValueError");
    assert_raises(run(-1), GenRaise::NpNegIntPow);
    assert_raises(run(-2), GenRaise::NpNegIntPow);
}

#[test]
fn math_sqrt_of_an_element_raises_below_zero_only() {
    // CPython 3.14: `math.sqrt(np.float64(0.0))` is 0.0; `math.sqrt(np.float64(-0.5))` raises
    // `ValueError: expected a nonnegative input, got -0.5`
    let src = "import math\n\ndef r(a: Array[float64, 1]) -> float:\n    return math.sqrt(a[0])\n";
    let run = |x| call_kernel(src, "r", &[f64_arr(&[x])], false);
    assert_eq!(run(0.0), KOut::F(0.0));
    assert_eq!(run(4.0), KOut::F(2.0));
    assert_eq!(GenRaise::MathValueDomain.class(), "ValueError");
    for x in [-0.5, -2.0] {
        assert!(
            matches!(run(x), KOut::Raise(c, _) if c == GenRaise::MathValueDomain.code()),
            "sqrt({x}): {:?}",
            run(x)
        );
    }
}

#[test]
fn a_str_index_equal_to_len_raises_index_error() {
    let src = "@wasm\ndef g(s: str, i: int) -> str:\n    return s[i]\n";
    let run = |i| call_kernel(src, "g", &[KArg::S("abc"), KArg::I(i)], true);
    assert_eq!(run(2), KOut::S("c".into()));
    assert_eq!(run(-3), KOut::S("a".into()));
    // CPython: `"abc"[3]` raises `IndexError: string index out of range`
    assert_raises(run(3), GenRaise::StrIndex);
}

#[test]
fn distinct_str_literals_each_return_their_own_text() {
    let src = "@wasm\ndef lit(k: int) -> str:\n    if k == 0:\n        return \"alpha\"\n    if k == 1:\n        return \"beta\"\n    return \"gamma\"\n";
    for (k, want) in [(0, "alpha"), (1, "beta"), (2, "gamma")] {
        assert_eq!(
            call_kernel(src, "lit", &[KArg::I(k)], true),
            KOut::S(want.into())
        );
    }
}

#[test]
fn a_list_index_equal_to_len_raises_index_error() {
    let src = "@wasm\ndef li(s: str, i: int) -> str:\n    return s.split(\",\")[i]\n";
    let run = |i| call_kernel(src, "li", &[KArg::S("a,b"), KArg::I(i)], true);
    assert_eq!(run(1), KOut::S("b".into()));
    // CPython: `"a,b".split(",")[2]` raises `IndexError: list index out of range`
    assert_raises(run(2), GenRaise::ListIndex);
}

#[test]
fn partition_on_an_empty_separator_raises_empty_separator() {
    let src = "@wasm\ndef pt(s: str, sep: str) -> str:\n    hd, mid, tl = s.partition(sep)\n    return hd + \"|\" + mid + \"|\" + tl\n";
    let run = |sep| call_kernel(src, "pt", &[KArg::S("a:b"), KArg::S(sep)], true);
    assert_eq!(run(":"), KOut::S("a|:|b".into()));
    // CPython: `"a:b".partition("")` raises `ValueError: empty separator`
    assert_raises(run(""), GenRaise::EmptySeparator);
}

#[test]
fn str_index_found_at_position_zero_does_not_raise() {
    let src = "@wasm\ndef ix(s: str, n: str) -> int:\n    return s.index(n)\n";
    let run = |n| call_kernel(src, "ix", &[KArg::S("abc"), KArg::S(n)], false);
    // CPython: `"abc".index("a")` is 0, `.index("c")` 2, `.index("z")` raises `ValueError: substring not found`
    assert_eq!(run("a"), KOut::I(0));
    assert_eq!(run("c"), KOut::I(2));
    assert_raises(run("z"), GenRaise::SubstringNotFound);
}

/// `str_literal_global` is reached only under the `str_literal_in_global` plant (a `test-faults` build): the
/// per-module literal cache must still give each literal its OWN global, so each branch returns its own text.
#[cfg(feature = "test-faults")]
#[test]
fn the_literal_global_cache_keeps_each_literal_in_its_own_global() {
    struct Clear;
    impl Drop for Clear {
        fn drop(&mut self) {
            pyths_codegen_wasm::test_faults::set_thread(None);
        }
    }
    pyths_codegen_wasm::test_faults::set_thread(Some("str_literal_in_global"));
    let _clear = Clear;
    distinct_str_literals_each_return_their_own_text();
    // the literals interned LAST in the pool (the runtime's own message texts, deduplicated): the last one's
    // cache global is the last global of the module, so a shifted global index is out of range
    let msgs = [
        "string index out of range",
        "object of type 'NoneType' has no len()",
        "substring not found",
        "empty separator",
        "slice step cannot be zero",
        "The fill character must be exactly one character long",
        "list index out of range",
        "ord() expected a character, but string of length ",
        " found",
    ];
    let mut src = "@wasm\ndef m(k: int) -> str:\n".to_string();
    for (k, t) in msgs.iter().enumerate() {
        src += &format!("    if k == {k}:\n        return {t:?}\n");
    }
    src += "    return \"alpha\"\n";
    for (k, t) in msgs.iter().enumerate() {
        assert_eq!(
            call_kernel(&src, "m", &[KArg::I(k as i64)], true),
            KOut::S(t.to_string())
        );
    }
}
