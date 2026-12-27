//! #534 C3 (validation SPOTs W-C5, W-C5b, W-C6, W-C10, W-C11, the raw entry, NC-C7, NC-C11, NC-C17,
//! NC-C24 (g), NC-C27, the `verify_final` (a)–(d) controls): the splicer and the publish gate, driven
//! on modules the shipped codegen emits (and on a hand-assembled module where today's admission
//! cannot produce the shape: a `dict` host import placed AFTER a placeholder, a frozen `math` import).

use std::collections::BTreeMap;

use pyths_codegen_wasm::codegen_wasm;
use pyths_codegen_wasm::crm::{self, Blob, Mutant, Options};
use wasm_encoder::{
    CodeSection, ConstExpr, ExportKind, ExportSection, Function, FunctionSection, GlobalSection,
    GlobalType, ImportSection, Instruction, MemorySection, MemoryType, Module, TypeSection,
    ValType,
};

fn compile(src: &str) -> pyths_codegen_wasm::WasmCodegenOutput {
    let m = pyths_parser::parse(src).expect("parse");
    let o = codegen_wasm(&m);
    assert!(!o.wasm.is_empty(), "no WASM: {:?}", o.rejected_functions);
    o
}

/// The memory minimum (pages) of a hand-assembled module: the spliced region `[0, SPLICE_END)` of the ONE layout
/// map plus one page (MU2 2.3: the UCD range made the region larger than the 3 pages these modules once declared).
fn covering_pages() -> u64 {
    (Blob::embedded().layout.splice_end as u64).div_ceil(65536) + 1
}

fn splice(bytes: &[u8], opts: &Options) -> Vec<u8> {
    crm::finalize_with(bytes, Blob::embedded(), opts).expect("finalize")
}

fn verify(bytes: &[u8]) -> Result<crm::FinalModule, Vec<String>> {
    crm::verify_final(bytes)
}

struct Inst {
    store: wasmi::Store<u32>,
    inst: wasmi::Instance,
}

fn instantiate(bytes: &[u8], host: bool) -> Result<Inst, String> {
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, bytes).map_err(|e| e.to_string())?;
    let mut store = wasmi::Store::new(&engine, 0u32);
    let mut linker = <wasmi::Linker<u32>>::new(&engine);
    if host {
        linker
            .func_wrap("math", "sqrt", |x: f64| -> f64 { x.sqrt() })
            .unwrap()
            .func_wrap(
                "env",
                "dict_get",
                |mut c: wasmi::Caller<'_, u32>, k: i32| -> i32 {
                    *c.data_mut() += 1;
                    k * 10
                },
            )
            .unwrap();
    }
    let inst = linker
        .instantiate(&mut store, &module)
        .map_err(|e| e.to_string())?
        .start(&mut store)
        .map_err(|e| e.to_string())?;
    Ok(Inst { store, inst })
}

impl Inst {
    fn f1(&mut self, name: &str, x: f64) -> Result<f64, String> {
        let f = self
            .inst
            .get_typed_func::<f64, f64>(&self.store, name)
            .map_err(|e| e.to_string())?;
        f.call(&mut self.store, x).map_err(|e| e.to_string())
    }
    fn f2(&mut self, name: &str, x: f64, y: f64) -> f64 {
        let f = self
            .inst
            .get_typed_func::<(f64, f64), f64>(&self.store, name)
            .unwrap();
        f.call(&mut self.store, (x, y)).unwrap()
    }
    fn i1(&mut self, name: &str, x: i32) -> i32 {
        let f = self
            .inst
            .get_typed_func::<i32, i32>(&self.store, name)
            .unwrap();
        f.call(&mut self.store, x).unwrap()
    }
    fn sp(&mut self) -> i32 {
        match self
            .inst
            .get_global(&self.store, "__crm_sp")
            .expect("__crm_sp exported")
            .get(&self.store)
        {
            wasmi::Val::I32(v) => v,
            other => panic!("{other:?}"),
        }
    }
    fn set_sp(&mut self, v: i32) {
        self.inst
            .get_global(&self.store, "__crm_sp")
            .unwrap()
            .set(&mut self.store, wasmi::Val::I32(v))
            .unwrap();
    }
}

fn close(a: f64, b: f64) -> bool {
    a == b || ((a - b).abs() <= 1e-13 * b.abs().max(1e-300))
}

/// W-C5's module: imports `cr_exp` (placeholder), `math.sqrt` (a frozen host import), `cr_sin`,
/// `env.dict_get` (a host import AFTER a placeholder: its index moves when the placeholders go) and
/// `cr_pow`; four user functions call them, and each other.
fn wc5_module() -> Vec<u8> {
    let mut m = Module::new();
    let mut t = TypeSection::new();
    t.ty().function([ValType::F64], [ValType::F64]); // 0
    t.ty()
        .function([ValType::F64, ValType::F64], [ValType::F64]); // 1
    t.ty().function([ValType::I32], [ValType::I32]); // 2
    m.section(&t);
    let mut im = ImportSection::new();
    im.import(
        "pythscribe:crm",
        "cr_exp",
        wasm_encoder::EntityType::Function(0),
    ); // 0
    im.import("math", "sqrt", wasm_encoder::EntityType::Function(0)); // 1
    im.import(
        "pythscribe:crm",
        "cr_sin",
        wasm_encoder::EntityType::Function(0),
    ); // 2
    im.import("env", "dict_get", wasm_encoder::EntityType::Function(2)); // 3
    im.import(
        "pythscribe:crm",
        "cr_pow",
        wasm_encoder::EntityType::Function(1),
    ); // 4
    m.section(&im);
    let mut fs = FunctionSection::new();
    for ty in [0, 1, 2, 1] {
        fs.function(ty); // 5 ua, 6 ub, 7 uc, 8 ud
    }
    m.section(&fs);
    let mut mem = MemorySection::new();
    mem.memory(MemoryType {
        minimum: covering_pages(),
        maximum: None,
        memory64: false,
        shared: false,
        page_size_log2: None,
    });
    m.section(&mem);
    let mut g = GlobalSection::new();
    g.global(
        GlobalType {
            val_type: ValType::I32,
            mutable: true,
            shared: false,
        },
        &ConstExpr::i32_const(0),
    );
    m.section(&g);
    let mut ex = ExportSection::new();
    for (n, i) in [("ua", 5), ("ub", 6), ("uc", 7), ("ud", 8)] {
        ex.export(n, ExportKind::Func, i);
    }
    ex.export("memory", ExportKind::Memory, 0);
    m.section(&ex);
    let mut c = CodeSection::new();
    let mut f = Function::new([]);
    for i in [
        Instruction::LocalGet(0),
        Instruction::Call(0),
        Instruction::LocalGet(0),
        Instruction::Call(1),
        Instruction::F64Add,
        Instruction::End,
    ] {
        f.instruction(&i);
    }
    c.function(&f); // ua(x) = exp(x) + sqrt(x)
    let mut f = Function::new([]);
    for i in [
        Instruction::LocalGet(0),
        Instruction::LocalGet(1),
        Instruction::Call(4),
        Instruction::LocalGet(1),
        Instruction::Call(2),
        Instruction::F64Add,
        Instruction::End,
    ] {
        f.instruction(&i);
    }
    c.function(&f); // ub(x, y) = pow(x, y) + sin(y)
    let mut f = Function::new([]);
    for i in [
        Instruction::LocalGet(0),
        Instruction::Call(3),
        Instruction::I32Const(1),
        Instruction::I32Add,
        Instruction::End,
    ] {
        f.instruction(&i);
    }
    c.function(&f); // uc(k) = dict_get(k) + 1
    let mut f = Function::new([]);
    for i in [
        Instruction::LocalGet(0),
        Instruction::Call(5),
        Instruction::LocalGet(0),
        Instruction::LocalGet(1),
        Instruction::Call(6),
        Instruction::F64Add,
        Instruction::End,
    ] {
        f.instruction(&i);
    }
    c.function(&f); // ud(x, y) = ua(x) + ub(x, y)
    m.section(&c);
    m.finish()
}

fn wasm_opt() -> Option<std::path::PathBuf> {
    let p = std::env::var_os("PYTHS_WASM_OPT")
        .map(std::path::PathBuf::from)
        .or_else(|| {
            let d = dirs_home().join("tools/binaryen-version_123/bin/wasm-opt.exe");
            d.is_file().then_some(d)
        })?;
    p.is_file().then_some(p)
}

fn dirs_home() -> std::path::PathBuf {
    std::path::PathBuf::from(
        std::env::var("USERPROFILE")
            .or_else(|_| std::env::var("HOME"))
            .unwrap_or_default(),
    )
}

fn run_wasm_opt(bytes: &[u8], level: &str) -> Vec<u8> {
    let tool = wasm_opt().expect("binaryen wasm-opt (PYTHS_WASM_OPT) is required for the -O2 arm");
    let dir = tempfile::tempdir().unwrap();
    let (i, o) = (dir.path().join("in.wasm"), dir.path().join("out.wasm"));
    std::fs::write(&i, bytes).unwrap();
    let st = std::process::Command::new(tool)
        .args([
            i.to_str().unwrap(),
            level,
            "--enable-mutable-globals",
            "-o",
            o.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(st.success());
    std::fs::read(o).unwrap()
}

fn check_wc5(bytes: &[u8]) {
    let fin = verify(bytes).unwrap_or_else(|p| panic!("verify_final: {p:?}"));
    let imports: Vec<_> = fin.imports().to_vec();
    assert_eq!(
        imports,
        vec![
            ("math".to_string(), "sqrt".to_string()),
            ("env".to_string(), "dict_get".to_string())
        ]
    );
    let mut i = instantiate(fin.bytes(), true).expect("instantiate");
    let top = i.sp();
    assert_eq!(top as u32, Blob::embedded().layout.stack_top);
    let mut dict_calls = 0;
    for k in 0..10_000u32 {
        let x = 0.25 + (k as f64) * 1e-4;
        let y = 1.5 - (k as f64) * 7e-5;
        match k % 4 {
            0 => assert!(close(i.f1("ua", x).unwrap(), x.exp() + x.sqrt()), "ua({x})"),
            1 => assert!(close(i.f2("ub", x, y), x.powf(y) + y.sin()), "ub({x}, {y})"),
            2 => {
                assert_eq!(i.i1("uc", k as i32), k as i32 * 10 + 1);
                dict_calls += 1;
            }
            _ => assert!(
                close(i.f2("ud", x, y), x.exp() + x.sqrt() + x.powf(y) + y.sin()),
                "ud"
            ),
        }
        assert_eq!(i.sp(), top, "__crm_sp not restored after call {k}");
    }
    assert_eq!(
        i.store.data(),
        &dict_calls,
        "every dict call reached its host import"
    );
}

#[test]
fn w_c5_interleaved_calls_reach_their_callees_raw_and_after_wasm_opt() {
    let src = wc5_module();
    let opts = Options {
        export_sp: true,
        ..Default::default()
    };
    check_wc5(&splice(&src, &opts));
    let opt = run_wasm_opt(&src, "-O2");
    check_wc5(&splice(&opt, &opts));
}

#[test]
fn nc_c7_an_off_by_one_remap_is_red() {
    let src = wc5_module();
    let bad = splice(
        &src,
        &Options {
            export_sp: true,
            mutant: Some(Mutant::RemapOffByOne),
            ..Default::default()
        },
    );
    // the publish gate cannot see a CALL-SITE retarget (bodies of USER code are not blob bodies), so the
    // value SPOT must: a call reaches the wrong callee (or the module is invalid)
    let red = match instantiate(&bad, true) {
        Err(_) => true,
        Ok(mut i) => !matches!(i.f1("ua", 0.5), Ok(v) if close(v, 0.5f64.exp() + 0.5f64.sqrt())),
    };
    assert!(red, "NC-C7: the off-by-one remap must be RED on W-C5");
}

#[test]
fn w_c5b_placeholder_dce_is_not_an_error() {
    let o = compile("import math\n\ndef f(x: float) -> float:\n    if False:\n        return math.sin(x)\n    return x + 1.0\n");
    let opt = run_wasm_opt(&o.wasm, "-O2");
    let parsed = pyths_codegen_wasm::cert::parse_wasm_imports(&opt).unwrap();
    assert!(
        parsed.iter().all(|i| i.module != crm::PLACEHOLDER_MODULE),
        "the dead placeholder survived wasm-opt"
    );
    let fin = splice(&opt, &Options::default());
    assert_eq!(fin, opt, "nothing survived: the splice is the identity");
    let f = verify(&fin).expect("valid");
    assert!(f.imports().is_empty());
    let mut i = instantiate(f.bytes(), false).unwrap();
    assert_eq!(i.f1("f", 1.0).unwrap(), 2.0);
}

fn sections(bytes: &[u8]) -> Vec<String> {
    wasmparser::Parser::new(0)
        .parse_all(bytes)
        .filter_map(|p| match p.ok()? {
            wasmparser::Payload::CustomSection(c) => Some(c.name().to_string()),
            _ => None,
        })
        .collect()
}

#[test]
fn nc_c24_g_a_crm_free_kernel_is_untouched_and_the_always_emit_map_mutant_is_red() {
    let o = compile("import math\n\ndef z(x: float, y: float) -> float:\n    return math.floor(x) + math.sqrt(y) + 2.0 * 3.0\n");
    assert!(
        o.crm_routines.is_empty() && o.math_imports.is_empty(),
        "{:?} {:?}",
        o.crm_routines,
        o.math_imports
    );
    let fin = splice(&o.wasm, &Options::default());
    assert_eq!(
        fin, o.wasm,
        "finalize must be the identity on a CRM-free module (+0)"
    );
    let s = sections(&fin);
    assert!(
        !s.iter()
            .any(|x| x.starts_with("pythscribe.crm") || x == "pythscribe.notices"),
        "{s:?}"
    );
    // no CRM region: the module keeps one page and its pool at 0 (a reserved region would move it)
    let mem = wasmparser::Parser::new(0)
        .parse_all(&fin)
        .find_map(|p| match p.ok()? {
            wasmparser::Payload::MemorySection(r) => r.into_iter().next().and_then(|m| m.ok()),
            _ => None,
        });
    assert_eq!(mem.unwrap().initial, 1);
    let bad = crm::finalize_with(
        &o.wasm,
        Blob::embedded(),
        &Options {
            mutant: Some(Mutant::AlwaysEmitMap),
            ..Default::default()
        },
    )
    .unwrap();
    assert_ne!(
        bad, o.wasm,
        "the always-emit-map mutant is RED (finalize(z0) != z0)"
    );
}

fn helper_copies(bytes: &[u8]) -> BTreeMap<String, usize> {
    // names of the appended functions, through the map + the blob units' name sections
    let map = wasmparser::Parser::new(0)
        .parse_all(bytes)
        .find_map(|p| match p.ok()? {
            wasmparser::Payload::CustomSection(c) if c.name() == crm::MAP_SECTION => {
                Some(String::from_utf8(c.data().to_vec()).unwrap())
            }
            _ => None,
        })
        .expect("map");
    let v: serde_json::Value = serde_json::from_str(&map).unwrap();
    let mut names: BTreeMap<String, usize> = BTreeMap::new();
    for f in v["funcs"].as_array().unwrap() {
        let unit = f[1].as_str().unwrap();
        let local = f[2].as_u64().unwrap() as u32;
        let u = Blob::embedded()
            .units
            .iter()
            .find(|u| u.name == unit)
            .unwrap();
        let name = wasmparser::Parser::new(0)
            .parse_all(&u.bytes)
            .find_map(|p| match p.ok()? {
                wasmparser::Payload::CustomSection(c) if c.name() == "name" => match c.as_known() {
                    wasmparser::KnownCustom::Name(n) => {
                        n.into_iter().find_map(|s| match s.ok()? {
                            wasmparser::Name::Function(m) => m
                                .into_iter()
                                .filter_map(|x| x.ok())
                                .find(|x| x.index == local)
                                .map(|x| x.name.to_string()),
                            _ => None,
                        })
                    }
                    _ => None,
                },
                _ => None,
            })
            .unwrap_or_default();
        *names.entry(name).or_default() += 1;
    }
    names
}

#[test]
fn w_c10_one_copy_of_each_shared_helper_and_nc_c17_is_red() {
    let o = compile("import math\n\ndef k(x: float, y: float) -> float:\n    return math.sin(x) + math.cos(x) + math.tan(x) + x ** y + math.exp(y)\n");
    let fin = splice(&o.wasm, &Options::default());
    verify(&fin).unwrap_or_else(|p| panic!("{p:?}"));
    let n = helper_copies(&fin);
    for h in [
        "fma",
        "scalbn",
        "__multi3",
        "__ashlti3",
        "__lshrti3",
        "round",
    ] {
        assert_eq!(n.get(h).copied(), Some(1), "W-C10: `{h}` copies: {n:?}");
    }
    let mut i = instantiate(&fin, false).unwrap();
    let want = 0.7f64.sin() + 0.7f64.cos() + 0.7f64.tan() + 0.7f64.powf(1.3) + 1.3f64.exp();
    assert!(close(i.f2("k", 0.7, 1.3), want));
    let raw = splice(
        &o.wasm,
        &Options {
            mutant: Some(Mutant::RawBodyHash),
            ..Default::default()
        },
    );
    let n2 = helper_copies(&raw);
    assert!(
        n2.get("fma").copied().unwrap_or(0) > 1,
        "NC-C17: without normalisation `fma` must be duplicated: {n2:?}"
    );
}

fn first_import_free(o: &pyths_codegen_wasm::WasmCodegenOutput) -> crm::FinalModule {
    pyths_codegen_wasm::crm::publish(
        &o.wasm,
        pyths_codegen_wasm::crm::Blob::embedded(),
        &Default::default(),
    )
    .unwrap_or_else(|e| panic!("{e}"))
}

#[test]
fn w_c6_math_kernels_have_zero_math_imports_and_instantiate_with_an_empty_import_object() {
    let srcs = [
        "import math\n\ndef a(x: float) -> float:\n    return math.exp(x) * math.log(x + 2.0)\n",
        "import math\n\ndef b(x: float, y: float) -> float:\n    return math.atan2(x, y) + math.asin(0.5) + math.acos(0.25) + math.atan(x)\n",
        "import math\n\ndef c(x: float) -> float:\n    return math.log2(x + 1.0) + math.log10(x + 1.0) + x ** 0.5\n",
        "from math import sin, pow\n\ndef d(x: float) -> float:\n    return sin(x) + pow(x, 3.0)\n",
    ];
    for src in srcs {
        let o = compile(src);
        assert!(o.math_imports.is_empty());
        let fin = first_import_free(&o);
        assert!(fin.imports().is_empty(), "{src}: {:?}", fin.imports());
        instantiate(fin.bytes(), false).unwrap_or_else(|e| panic!("{src}: {e}"));
    }
}

#[test]
fn raw_entry_canonicalizes_a_payload_nan_and_nc_c11_is_red() {
    let o = compile("import math\n\ndef k(x: float) -> float:\n    return math.sin(x)\n");
    let fin = splice(
        &o.wasm,
        &Options {
            export_raw: vec!["sin".into()],
            export_core: true,
            ..Default::default()
        },
    );
    verify(&fin).unwrap_or_else(|p| panic!("{p:?}"));
    let mut i = instantiate(&fin, false).unwrap();
    let payload = f64::from_bits(0x7ff8_0000_0000_dead);
    assert_eq!(
        i.f1("__crm_sin", payload).unwrap().to_bits(),
        0x7ff8_0000_0000_0000,
        "the raw entry keeps canonicalization"
    );
    assert_eq!(
        i.f1("k", payload).unwrap().to_bits(),
        0x7ff8_0000_0000_0000,
        "the call-site wrapper canonicalizes"
    );
    let core = i.f1("cr_sin", payload).unwrap().to_bits();
    // NC-C11: the core entry shows the payload propagating on this lane (x86-64/AArch64 hardware)
    assert_ne!(
        core, 0x7ff8_0000_0000_0000,
        "the payload must propagate through the uncanonicalized core here"
    );
    let bad = splice(
        &o.wasm,
        &Options {
            export_raw: vec!["sin".into()],
            export_core: true,
            mutant: Some(Mutant::NoCanon),
            ..Default::default()
        },
    );
    let mut b = instantiate(&bad, false).unwrap();
    // r1 B2: the wrapper canonicalizes the INPUT too, so a payload input no longer reaches the core; the
    // output canonicalizer's own witness is a NaN the core GENERATES (sin(inf) = inf - inf: the host's
    // default NaN, 0xfff8... on x86-64, which is not the canonical pattern)
    let generated = b.f1("cr_sin", f64::INFINITY).unwrap().to_bits();
    if generated != 0x7ff8_0000_0000_0000 {
        assert_ne!(
            b.f1("__crm_sin", f64::INFINITY).unwrap().to_bits(),
            0x7ff8_0000_0000_0000,
            "NC-C11: the result canonicalizer removed -> RED"
        );
        assert_eq!(
            i.f1("__crm_sin", f64::INFINITY).unwrap().to_bits(),
            0x7ff8_0000_0000_0000,
            "the product entry canonicalizes the generated NaN"
        );
    } else {
        // AArch64's default NaN IS the canonical pattern: the value arm is inapplicable on that lane
        // (T7: inapplicable is not pass); the gate arm below still holds everywhere
        if !cfg!(target_arch = "aarch64") {
            panic!("NC-C11: the core generated the canonical NaN on a non-AArch64 lane: the value witness is vacuous");
        }
    }
    assert!(
        verify(&bad).is_err(),
        "and the publish gate refuses the mutant's generated bodies"
    );
}

#[test]
fn a_production_splice_exports_no_cr_or_crm_name() {
    let o = compile(
        "import math\n\ndef k(x: float, y: float) -> float:\n    return math.exp(x) + x ** y\n",
    );
    let fin = first_import_free(&o);
    let exports: Vec<String> = wasmparser::Parser::new(0)
        .parse_all(fin.bytes())
        .filter_map(|p| match p.ok()? {
            wasmparser::Payload::ExportSection(r) => Some(
                r.into_iter()
                    .filter_map(|e| e.ok())
                    .map(|e| e.name.to_string())
                    .collect::<Vec<_>>(),
            ),
            _ => None,
        })
        .flatten()
        .collect();
    assert!(
        exports
            .iter()
            .all(|e| !e.starts_with("cr_") && !e.starts_with("__crm_")),
        "{exports:?}"
    );
}

#[test]
fn the_abi_section_carries_no_function_index_and_survives_the_splice_verbatim() {
    let o = compile("import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n");
    let fin = first_import_free(&o);
    let abi = |b: &[u8]| -> Vec<u8> {
        wasmparser::Parser::new(0)
            .parse_all(b)
            .find_map(|p| match p.ok()? {
                wasmparser::Payload::CustomSection(c)
                    if c.name() == pyths_codegen_wasm::abi::ABI_SECTION_NAME =>
                {
                    Some(c.data().to_vec())
                }
                _ => None,
            })
            .unwrap()
    };
    assert_eq!(abi(&o.wasm), abi(fin.bytes()));
    let j: serde_json::Value = serde_json::from_slice(&abi(fin.bytes())).unwrap();
    // every exports row is keyed by NAME; no field holds a function index
    let text = j.to_string();
    assert!(
        !text.contains("\"index\"")
            && !text.contains("\"func_index\"")
            && !text.contains("\"funcidx\""),
        "{text}"
    );
}

// ---------------------------------------------------------------- verify_final (a)-(d) controls

fn exp_kernel() -> Vec<u8> {
    let o = compile("import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n");
    splice(&o.wasm, &Options::default())
}

#[test]
fn verify_a_a_surviving_placeholder_is_red() {
    let o = compile("import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n");
    let p = verify(&o.wasm).unwrap_err();
    assert!(
        p.iter()
            .any(|x| x.contains("(a)") && x.contains("pythscribe:crm.cr_exp")),
        "{p:?}"
    );
}

fn body_ranges(b: &[u8]) -> Vec<std::ops::Range<usize>> {
    wasmparser::Parser::new(0)
        .parse_all(b)
        .filter_map(|p| match p.ok()? {
            wasmparser::Payload::CodeSectionEntry(f) => Some(f.range()),
            _ => None,
        })
        .collect()
}

#[test]
fn verify_b_one_flipped_opcode_in_an_appended_body_is_red_by_construction() {
    let fin = exp_kernel();
    let r = body_ranges(&fin);
    // the first appended body is cr_exp's unit function; flip an f64.add (0xa0) -> f64.sub (0xa1)
    let mut bad = fin.clone();
    let mut hit = false;
    for rg in r.iter().skip(2) {
        if let Some(k) = bad[rg.clone()].iter().position(|&b| b == 0xa0) {
            bad[rg.start + k] = 0xa1;
            hit = true;
            break;
        }
    }
    assert!(hit);
    let p = verify(&bad).unwrap_err();
    assert!(
        p.iter()
            .any(|x| x.contains("(b)") && x.contains("body differs from the blob")),
        "{p:?}"
    );
}

#[test]
fn verify_c_omitted_or_edited_notices_are_red() {
    let o = compile("import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n");
    let bad = splice(
        &o.wasm,
        &Options {
            mutant: Some(Mutant::OmitNotices),
            ..Default::default()
        },
    );
    assert!(verify(&bad)
        .unwrap_err()
        .iter()
        .any(|x| x.contains("(c)") && x.contains("missing")));
    let mut edited = exp_kernel();
    let needle = b"Permission is hereby granted";
    let k = edited
        .windows(needle.len())
        .position(|w| w == needle)
        .unwrap();
    edited[k] = b'p';
    assert!(verify(&edited)
        .unwrap_err()
        .iter()
        .any(|x| x.contains("(c)") && x.contains("differs")));
}

fn exp_data(fin: &[u8]) -> (usize, usize) {
    // (offset in the file, length) of exp's spliced data segment
    let u = Blob::embedded()
        .units
        .iter()
        .find(|u| u.name == "exp")
        .unwrap();
    let d = u.data.unwrap();
    let blob_seg = wasmparser::Parser::new(0)
        .parse_all(&u.bytes)
        .find_map(|p| match p.ok()? {
            wasmparser::Payload::DataSection(r) => r
                .into_iter()
                .next()
                .and_then(|x| x.ok())
                .map(|x| x.data.to_vec()),
            _ => None,
        })
        .unwrap();
    assert_eq!(blob_seg.len() as u32, d.1 - d.0);
    let k = fin
        .windows(blob_seg.len())
        .position(|w| w == blob_seg.as_slice())
        .unwrap();
    (k, blob_seg.len())
}

#[test]
fn nc_c27_i_a_data_only_edit_is_red_and_semantically_live() {
    let fin = exp_kernel();
    let (k, n) = exp_data(&fin);
    // sandwich: find a byte of exp's table whose edit changes a value (the edit is semantically live)
    let o = compile("import math\n\ndef k(x: float) -> float:\n    return math.exp(x)\n");
    let _ = o;
    let mut clean = instantiate(&fin, false).unwrap();
    let rows: Vec<f64> = (0..400).map(|j| -3.0 + j as f64 * 0.0153).collect();
    let want: Vec<u64> = rows
        .iter()
        .map(|x| clean.f1("k", *x).unwrap().to_bits())
        .collect();
    let mut found = None;
    for off in (0..n).step_by(8).map(|o| o + 6) {
        let mut bad = fin.clone();
        bad[k + off] ^= 0x10;
        let mut b = instantiate(&bad, false).unwrap();
        if rows
            .iter()
            .zip(&want)
            .any(|(x, w)| b.f1("k", *x).unwrap().to_bits() != *w)
        {
            found = Some(bad);
            break;
        }
    }
    let bad = found.expect("no exercised table byte found: the data control would be vacuous");
    let p = verify(&bad).unwrap_err();
    assert!(p.iter().any(|x| x.contains("(d)") && x.contains("`exp` data segment differs at layout offset")), "{p:?}");
}

#[test]
fn nc_c27_ii_iii_offset_only_and_init_edits_are_red() {
    let fin = exp_kernel();
    // (ii) the segment's i32.const offset +8, bytes untouched: re-encode the data section
    let base = Blob::embedded()
        .units
        .iter()
        .find(|u| u.name == "exp")
        .unwrap()
        .data
        .unwrap()
        .0 as i32;
    let moved = rewrite_i32_const_in_data(&fin, base, base + 8);
    let p = verify(&moved).unwrap_err();
    assert!(
        p.iter().any(
            |x| x.contains("(d)") && x.contains(&format!("at {}, expected {}", base + 8, base))
        ),
        "{p:?}"
    );
    // (iii) `__crm_sp` init STACK_TOP - 16
    let top = Blob::embedded().layout.stack_top as i32;
    let bad = rewrite_global_init(&fin, top, top - 16);
    assert!(verify(&bad)
        .unwrap_err()
        .iter()
        .any(|x| x.contains("`__crm_sp` init")));
}

fn sleb(v: i32) -> Vec<u8> {
    let mut out = vec![];
    wasm_encoder::Encode::encode(&ConstExpr::i32_const(v), &mut out);
    out
}

fn rewrite_i32_const_in_data(fin: &[u8], from: i32, to: i32) -> Vec<u8> {
    // an active data segment header is: flag 0x00, i32.const <sleb>, end; keep LEB widths equal
    let (a, b) = (sleb(from), sleb(to));
    assert_eq!(a.len(), b.len());
    let mut pat = vec![0x00];
    pat.extend(&a);
    let k = fin
        .windows(pat.len())
        .rposition(|w| w == pat.as_slice())
        .unwrap();
    let mut out = fin.to_vec();
    out[k + 1..k + 1 + b.len()].copy_from_slice(&b);
    out
}

fn rewrite_global_init(fin: &[u8], from: i32, to: i32) -> Vec<u8> {
    let (a, b) = (sleb(from), sleb(to));
    assert_eq!(a.len(), b.len());
    let mut pat = vec![0x7f, 0x01];
    pat.extend(&a);
    let k = fin
        .windows(pat.len())
        .position(|w| w == pat.as_slice())
        .unwrap();
    let mut out = fin.to_vec();
    out[k + 2..k + 2 + b.len()].copy_from_slice(&b);
    out
}

#[test]
fn nc_c27_iv_a_user_segment_inside_the_region_is_red() {
    // a module with a USER data segment (today's admission pools no string in a math kernel, so it is
    // hand-assembled): at SPLICE_END it is GREEN; moved into [STACK_TOP, SPLICE_END) it is RED
    let lay = &Blob::embedded().layout;
    let build = |at: u32| -> Vec<u8> {
        let mut m = Module::new();
        let mut t = TypeSection::new();
        t.ty().function([ValType::F64], [ValType::F64]);
        m.section(&t);
        let mut im = ImportSection::new();
        im.import(
            "pythscribe:crm",
            "cr_exp",
            wasm_encoder::EntityType::Function(0),
        );
        m.section(&im);
        let mut fs = FunctionSection::new();
        fs.function(0);
        m.section(&fs);
        let mut mem = MemorySection::new();
        mem.memory(MemoryType {
            minimum: covering_pages(),
            maximum: None,
            memory64: false,
            shared: false,
            page_size_log2: None,
        });
        m.section(&mem);
        let mut ex = ExportSection::new();
        ex.export("k", ExportKind::Func, 1);
        m.section(&ex);
        let mut c = CodeSection::new();
        let mut f = Function::new([]);
        for i in [
            Instruction::LocalGet(0),
            Instruction::Call(0),
            Instruction::End,
        ] {
            f.instruction(&i);
        }
        c.function(&f);
        m.section(&c);
        let mut d = wasm_encoder::DataSection::new();
        d.active(
            0,
            &ConstExpr::i32_const(at as i32),
            b"hello".iter().copied(),
        );
        m.section(&d);
        m.finish()
    };
    let good = splice(&build(lay.splice_end), &Options::default());
    verify(&good).unwrap_or_else(|p| panic!("{p:?}"));
    let bad = splice(&build(lay.stack_top + 8), &Options::default());
    let p = verify(&bad).unwrap_err();
    assert!(p.iter().any(|x| x.contains("overlap")), "{p:?}");
}

#[test]
fn nc_c27_v_vi_tampered_maps_are_red_with_the_crm_blob_alone() {
    let fin = exp_kernel();
    let mut b = Blob::embedded().clone();
    b.layout.needs.insert("CRM_need".into(), b.layout.stack_top);
    let p = crm::verify_final_with(&fin, &b).unwrap_err();
    assert!(
        p.iter()
            .any(|x| x.contains("`STACK_TOP`") && x.contains("CRM_need")),
        "{p:?}"
    );
    let mut b = Blob::embedded().clone();
    let crm_end = b.layout.ranges[0].end;
    b.layout.ranges[1] = crm::Range {
        name: "UCD".into(),
        start: crm_end - 16,
        end: crm_end + 16,
    };
    assert!(crm::verify_final_with(&fin, &b)
        .unwrap_err()
        .iter()
        .any(|x| x.contains("ranges overlap")));
    let mut b = Blob::embedded().clone();
    let top = b.layout.stack_top;
    b.layout.ranges[1] = crm::Range {
        name: "UCD".into(),
        start: top - 16,
        end: top,
    };
    assert!(crm::verify_final_with(&fin, &b)
        .unwrap_err()
        .iter()
        .any(|x| x.contains("UCD range below `STACK_TOP`")));
}

#[test]
fn nc_c27_vii_viii_raw_entry_and_cross_consumer_edges_are_red_at_the_splicer() {
    let o =
        compile("import math\n\ndef k(x: float) -> float:\n    return math.exp(x) + math.sin(x)\n");
    let e = crm::finalize_with(
        &o.wasm,
        Blob::embedded(),
        &Options {
            export_raw: vec!["exp".into(), "sin".into()],
            mutant: Some(Mutant::CallRawEntry),
            ..Default::default()
        },
    )
    .unwrap_err();
    assert!(e.contains("cr_exp -> __crm_sin (raw entry)"), "{e}");
    let e = crm::finalize_with(
        &o.wasm,
        Blob::embedded(),
        &Options {
            mutant: Some(Mutant::ConsumerTag("fma".into())),
            ..Default::default()
        },
    )
    .unwrap_err();
    assert!(
        e.contains("cross-consumer call") && e.contains("-> fma (CRM -> UCD)"),
        "{e}"
    );
}

#[test]
fn w_c11_a_forced_low_stack_traps_out_of_bounds_never_a_silent_write() {
    let o = compile("import math\n\ndef k(x: float) -> float:\n    return math.tan(x)\n");
    let fin = splice(
        &o.wasm,
        &Options {
            export_core: true,
            export_sp: true,
            ..Default::default()
        },
    );
    let mut i = instantiate(&fin, false).unwrap();
    // a slow-path tan argument (its frame is the largest of the blob) through the core entry
    let x = f64::from_bits(0x3fd0_e1a5_3f6d_2ea1);
    let clean = i.f1("cr_tan", x).unwrap();
    i.set_sp(16);
    let r = i.f1("cr_tan", x);
    assert!(
        r.is_err() || r.as_ref().unwrap().to_bits() == clean.to_bits(),
        "a wrapped frame must trap, never corrupt"
    );
    // a heavier slow-path search: some input must actually take a frame, so the forcing must trap
    let mut trapped = false;
    for j in 0..2000u64 {
        let x = f64::from_bits(0x4000_0000_0000_0000 + j * 0x0000_1234_5678_9abc);
        let mut i = instantiate(&fin, false).unwrap();
        i.set_sp(16);
        if i.f1("cr_tan", x).is_err() {
            trapped = true;
            break;
        }
    }
    assert!(
        trapped,
        "no tan argument used its shadow-stack frame under the forced pointer (W-C11 vacuous)"
    );
}

#[test]
fn the_math_lowering_table_covers_exactly_math_functions() {
    use pyths_codegen_wasm::emit::{math_lowering, MathLowering, MATH_FUNCTIONS};
    let mut crm_names = vec![];
    for (n, _) in MATH_FUNCTIONS {
        match math_lowering(n).unwrap_or_else(|| panic!("{n}: no lowering")) {
            MathLowering::Crm => crm_names.push(*n),
            MathLowering::Native(_) => {
                assert!(matches!(*n, "sqrt" | "fabs" | "floor" | "ceil"), "{n}")
            }
        }
    }
    crm_names.sort();
    let mut want: Vec<&str> = crm::CRM_ROUTINES.to_vec();
    want.sort();
    assert_eq!(crm_names, want);
}

#[test]
fn every_embedded_unit_passes_wasmparser_mvp_validation() {
    let mut f = wasmparser::WasmFeatures::empty();
    f.insert(wasmparser::WasmFeatures::MUTABLE_GLOBAL);
    f.insert(wasmparser::WasmFeatures::FLOATS);
    for u in &Blob::embedded().units {
        wasmparser::Validator::new_with_features(f)
            .validate_all(&u.bytes)
            .unwrap_or_else(|e| panic!("blob unit {} is not MVP: {e}", u.name));
    }
}

#[path = "support/a9.rs"]
mod a9;

/// W-C6 over the corpora (wasm_net, Livermore, the demos, the math witnesses, the examples): every emitted
/// module is spliced, passes the publish gate, has NO `math` import unless a frozen arm keeps one, no
/// surviving placeholder, and a non-frozen one instantiates with an EMPTY import object.
#[test]
fn w_c6_every_corpus_module_finalizes_verifies_and_is_host_neutral() {
    let (mut total, mut with_crm, mut with_heap_and_crm) = (0, 0, 0);
    for (label, src) in a9::corpus() {
        let Ok(m) = pyths_parser::parse(&src) else {
            continue;
        };
        let o = codegen_wasm(&m);
        if o.wasm.is_empty() {
            continue;
        }
        total += 1;
        with_crm += usize::from(!o.crm_routines.is_empty());
        let fin = pyths_codegen_wasm::crm::publish(
            &o.wasm,
            pyths_codegen_wasm::crm::Blob::embedded(),
            &Default::default(),
        )
        .unwrap_or_else(|e| panic!("{label}: {e}"));
        // r1 B1: a module with BOTH a heap (`__alloc`) and a spliced routine is the shape r0 never ran
        if !o.crm_routines.is_empty() && has_export(fin.bytes(), "__alloc") {
            with_heap_and_crm += 1;
        }
        let math: Vec<_> = fin.imports().iter().filter(|(m, _)| m == "math").collect();
        // #493b Mb1a: NO module imports `math` (the frozen array arm that kept the host import is gone)
        assert!(math.is_empty(), "{label}: a module imports {math:?}");
        if fin.imports().is_empty() {
            instantiate(fin.bytes(), false).unwrap_or_else(|e| panic!("{label}: {e}"));
        }
    }
    eprintln!("W-C6: {total} modules, {with_crm} with CORE-MATH routines, {with_heap_and_crm} with a heap AND routines");
    assert!(
        total >= 70 && with_crm >= 10,
        "corpus too small: {total} modules, {with_crm} with CORE-MATH routines"
    );
    assert!(
        with_heap_and_crm >= WC6_HEAP_AND_CRM_FLOOR,
        "only {with_heap_and_crm} heap+CORE-MATH modules: the B1 rerun is vacuous"
    );
}

// ------------------------------------------------------------------ r1 B1: the publish-gate store walk

/// B1's fail-before reproducer (r1 review, `mix2.ps`): a list literal AND a math call in one kernel. The
/// list header store `addr; i32.const 3; i32.store` carries a constant VALUE, which the r0 scan read as a
/// constant ADDRESS 3 and refused. GREEN SPOT: it compiles, splices, passes the gate, instantiates with an
/// empty import object, and `list_and_exp(n) == exp(xs[n % 3])` bit for bit against the same module's
/// own `math.exp` kernel.
const MIX2: &str = "import math\n\ndef list_and_exp(n: int) -> float:\n    xs = [1.0, 2.0, 3.0]\n    return math.exp(xs[n % 3])\n\ndef e(x: float) -> float:\n    return math.exp(x)\n";

#[test]
fn b1_mix2_a_list_literal_and_a_math_call_pass_the_gate() {
    let o = compile(MIX2);
    assert!(
        o.rejected_functions.is_empty(),
        "{:?}",
        o.rejected_functions
    );
    let fin = first_import_free(&o);
    assert!(fin.imports().is_empty(), "{:?}", fin.imports());
    let mut i = instantiate(fin.bytes(), false).unwrap();
    for n in 0..6 {
        let want = i.f1("e", [1.0, 2.0, 3.0][n % 3]).unwrap();
        let f = i
            .inst
            .get_typed_func::<i64, f64>(&i.store, "list_and_exp")
            .unwrap();
        let got = f.call(&mut i.store, n as i64).unwrap();
        assert_eq!(got.to_bits(), want.to_bits(), "n = {n}");
    }
    // the module really stores a constant VALUE right before a store (the shape r0 misread)
    let mut seen = false;
    for b in body_ops(fin.bytes()) {
        for w in b.windows(2) {
            if w[0].starts_with("I32Const") && w[1].starts_with("I32Store") {
                seen = true;
            }
        }
    }
    assert!(
        seen,
        "mix2 no longer has the `i32.const v; i32.store` shape: the SPOT is vacuous"
    );
}

fn body_ops(bytes: &[u8]) -> Vec<Vec<String>> {
    let mut out = vec![];
    for p in wasmparser::Parser::new(0).parse_all(bytes) {
        if let Ok(wasmparser::Payload::CodeSectionEntry(b)) = p {
            let mut v = vec![];
            let mut r = b.get_operators_reader().unwrap();
            while !r.eof() {
                v.push(format!("{:?}", r.read().unwrap()));
            }
            out.push(v);
        }
    }
    out
}

/// A placeholder-bearing module with one user writer `w(p: i32)` whose body is `body`, an optional
/// exported `__heap_ptr` with init `heap`, and the memory minimum covering SPLICE_END.
fn writer_module(body: &[Instruction<'_>], heap: Option<i32>) -> Vec<u8> {
    let lay = &Blob::embedded().layout;
    let mut m = Module::new();
    let mut t = TypeSection::new();
    t.ty().function([ValType::F64], [ValType::F64]); // 0
    t.ty().function([ValType::I32], []); // 1
    m.section(&t);
    let mut im = ImportSection::new();
    im.import(
        "pythscribe:crm",
        "cr_exp",
        wasm_encoder::EntityType::Function(0),
    );
    m.section(&im);
    let mut fs = FunctionSection::new();
    fs.function(0); // 1: k
    fs.function(1); // 2: w
    m.section(&fs);
    let mut mem = MemorySection::new();
    mem.memory(MemoryType {
        minimum: (lay.splice_end as u64).div_ceil(65536) + 1,
        maximum: None,
        memory64: false,
        shared: false,
        page_size_log2: None,
    });
    m.section(&mem);
    if let Some(h) = heap {
        let mut g = GlobalSection::new();
        g.global(
            GlobalType {
                val_type: ValType::I32,
                mutable: true,
                shared: false,
            },
            &ConstExpr::i32_const(h),
        );
        m.section(&g);
    }
    let mut ex = ExportSection::new();
    ex.export("k", ExportKind::Func, 1);
    ex.export("w", ExportKind::Func, 2);
    ex.export("memory", ExportKind::Memory, 0);
    if heap.is_some() {
        ex.export("__heap_ptr", ExportKind::Global, 0);
    }
    m.section(&ex);
    let mut c = CodeSection::new();
    let mut f = Function::new([]);
    for i in [
        Instruction::LocalGet(0),
        Instruction::Call(0),
        Instruction::End,
    ] {
        f.instruction(&i);
    }
    c.function(&f);
    let mut f = Function::new([]);
    for i in body {
        f.instruction(i);
    }
    f.instruction(&Instruction::End);
    c.function(&f);
    m.section(&c);
    m.finish()
}

fn mem(offset: u64) -> wasm_encoder::MemArg {
    wasm_encoder::MemArg {
        offset,
        align: 0,
        memory_index: 0,
    }
}

#[test]
fn b1_the_store_walk_flags_only_a_provably_constant_address() {
    use Instruction as I;
    let lay = &Blob::embedded().layout;
    let top = lay.splice_end as i32;
    // (name, body, Some(address) = RED naming it | None = GREEN)
    let cases: Vec<(&str, Vec<I<'_>>, Option<u64>)> = vec![
        // GREEN: the r0 false refusal -- a constant VALUE stored at a computed address
        (
            "value-const",
            vec![I::LocalGet(0), I::I32Const(3), I::I32Store(mem(0))],
            None,
        ),
        (
            "value-const-i64",
            vec![I::LocalGet(0), I::I64Const(7), I::I64Store(mem(4))],
            None,
        ),
        // GREEN: a constant address ABOVE the region (the pool / heap live there)
        (
            "addr-above",
            vec![I::I32Const(top), I::I32Const(0), I::I32Store(mem(0))],
            None,
        ),
        // GREEN: a constant consumed by an earlier operator is not the address
        (
            "consumed-const",
            vec![
                I::I32Const(100),
                I::Drop,
                I::LocalGet(0),
                I::I32Const(5),
                I::I32Store(mem(0)),
            ],
            None,
        ),
        (
            "added-const",
            vec![
                I::LocalGet(0),
                I::I32Const(16),
                I::I32Add,
                I::I32Const(1),
                I::I32Store(mem(0)),
            ],
            None,
        ),
        // RED: a constant address inside [0, SPLICE_END)
        (
            "addr-const",
            vec![I::I32Const(100), I::I32Const(0), I::I32Store(mem(0))],
            Some(100),
        ),
        // RED: the value computed by TWO operators (r0's "previous instruction" heuristic missed it)
        (
            "addr-const-computed-value",
            vec![
                I::I32Const(100),
                I::LocalGet(0),
                I::F64ConvertI32S,
                I::F64Store(mem(0)),
            ],
            Some(100),
        ),
        // RED: the static offset counts
        (
            "addr-plus-offset",
            vec![I::I32Const(50), I::I32Const(7), I::I32Store(mem(16))],
            Some(66),
        ),
        // RED: inside a structured block
        (
            "in-if",
            vec![
                I::LocalGet(0),
                I::If(wasm_encoder::BlockType::Empty),
                I::I32Const(200),
                I::I32Const(1),
                I::I32Store8(mem(0)),
                I::End,
            ],
            Some(200),
        ),
        // RED: a bulk-memory write's destination
        (
            "memory-fill",
            vec![
                I::I32Const(64),
                I::I32Const(0),
                I::I32Const(8),
                I::MemoryFill(0),
            ],
            Some(64),
        ),
    ];
    for (name, body, want) in cases {
        let fin = splice(&writer_module(&body, None), &Options::default());
        let r = verify(&fin);
        match want {
            None => {
                r.unwrap_or_else(|p| panic!("{name}: a correct program refused: {p:?}"));
            }
            Some(a) => {
                let p = r
                    .err()
                    .unwrap_or_else(|| panic!("{name}: a constant store at {a} passed the gate"));
                assert!(
                    p.iter()
                        .any(|x| x.contains(&format!("constant address {a}"))),
                    "{name}: {p:?}"
                );
            }
        }
    }
}

#[test]
fn b1_the_by_construction_facts_are_gate_checked() {
    let lay = &Blob::embedded().layout;
    let body = [
        Instruction::LocalGet(0),
        Instruction::I32Const(3),
        Instruction::I32Store(mem(0)),
    ];
    // the heap base: at SPLICE_END GREEN, inside the region RED
    let good = splice(
        &writer_module(&body, Some(lay.splice_end as i32)),
        &Options::default(),
    );
    verify(&good).unwrap_or_else(|p| panic!("{p:?}"));
    let bad = splice(&writer_module(&body, Some(8)), &Options::default());
    let p = verify(&bad).unwrap_err();
    assert!(p.iter().any(|x| x.contains("`__heap_ptr` init")), "{p:?}");
    // the memory minimum: edited below SPLICE_END after the splice -> RED
    let mut fin = good.clone();
    let mut done = false;
    for pl in wasmparser::Parser::new(0).parse_all(&good) {
        if let Ok(wasmparser::Payload::MemorySection(r)) = pl {
            let at = r.range().start; // [count][flags][min LEB]
            assert_eq!((fin[at], fin[at + 1]), (1, 0));
            assert!(fin[at + 2] < 0x80, "a one-byte LEB minimum");
            fin[at + 2] = 1;
            done = true;
        }
    }
    assert!(done);
    let p = verify(&fin).unwrap_err();
    assert!(p.iter().any(|x| x.contains("memory minimum")), "{p:?}");
    // and every codegen-emitted heap module carries the base at or above its reservation (A4-F: a CORE-MATH-only
    // module reserves `reserve_end(["CRM"])` = SRE_END, the pre-NUM SPLICE_END)
    let o = compile(MIX2);
    let fin = first_import_free(&o);
    let mut heap = None;
    for pl in wasmparser::Parser::new(0).parse_all(fin.bytes()) {
        if let Ok(wasmparser::Payload::GlobalSection(r)) = pl {
            let g = r.into_iter().next().unwrap().unwrap();
            let mut ops = g.init_expr.get_operators_reader();
            if let Ok(wasmparser::Operator::I32Const { value }) = ops.read() {
                heap = Some(value);
            }
        }
    }
    assert!(heap.unwrap() as u32 >= lay.reserve_end(["CRM"]), "{heap:?}");
}

/// W-C6 (r1 B1 rerun): kernels that have BOTH a heap object AND a math call splice, pass the gate,
/// instantiate, and agree with a heap-free twin. r0's corpus run held no such module, which is how B1
/// shipped. The WASM subset admits lists (literals, params, element stores) as its heap objects today; a
/// `str` / `dict` / `tuple` value with a math call is refused by admission (probed at the r1 fix), so
/// those shapes cannot reach the gate.
#[test]
fn w_c6_heap_and_math_kernels_pass_the_gate() {
    let srcs = [
        MIX2,
        "import math\n\ndef c(n: int) -> float:\n    ws = [0.25, 0.5, 0.25]\n    s = 0.0\n    for w in ws:\n        s += w * math.cos(w * n)\n    return s\n",
        "import math\n\ndef d(xs: list[float], ys: list[float]) -> float:\n    s = 0.0\n    for i in range(len(xs)):\n        s += math.atan2(ys[i], xs[i]) ** 2.0\n    return s\n",
        "import math\n\ndef k2(n: int) -> float:\n    xs = [1.0, 2.0, 3.0]\n    xs[n % 3] = math.sqrt(2.0)\n    return math.tan(xs[0]) + math.asin(0.5) + math.log2(xs[2])\n",
        "import math\n\ndef q(xs: list[float]) -> float:\n    s = 0.0\n    for x in xs:\n        s += math.exp(-x * x)\n    return s\n",
        "import math\n\ndef cv(codes: list[int]) -> float:\n    n = 0\n    for c in codes:\n        if c == 97 or c == 101:\n            n = n + 1\n    return math.log(n + 1.0) + math.acos(0.0) + math.log10(n + 2.0)\n",
    ];
    let mut built = 0;
    for src in srcs {
        let o = compile(src);
        assert!(
            o.rejected_functions.is_empty(),
            "{src}: {:?}",
            o.rejected_functions
        );
        assert!(!o.crm_routines.is_empty(), "{src}: no CORE-MATH routine");
        let fin = pyths_codegen_wasm::crm::publish(
            &o.wasm,
            pyths_codegen_wasm::crm::Blob::embedded(),
            &Default::default(),
        )
        .unwrap_or_else(|e| panic!("{src}: {e}"));
        assert!(has_export(fin.bytes(), "__alloc"), "{src}: no heap");
        assert!(fin.imports().is_empty(), "{src}: {:?}", fin.imports());
        instantiate(fin.bytes(), false).unwrap_or_else(|e| panic!("{src}: {e}"));
        built += 1;
    }
    assert_eq!(built, srcs.len());
    // k2: the element store and the math results, against the closed forms on this lane
    let o = compile(srcs[3]);
    let mut i = instantiate(first_import_free(&o).bytes(), false).unwrap();
    let f = i.inst.get_typed_func::<i64, f64>(&i.store, "k2").unwrap();
    let r0 = f.call(&mut i.store, 0).unwrap();
    let r2 = f.call(&mut i.store, 2).unwrap();
    let o_ref = compile("import math\n\ndef t(x: float) -> float:\n    return math.tan(x)\n\ndef l(x: float) -> float:\n    return math.log2(x)\n\ndef a(x: float) -> float:\n    return math.asin(x)\n");
    let mut j = instantiate(first_import_free(&o_ref).bytes(), false).unwrap();
    let (t1, ts, l3, ls, a5) = (
        j.f1("t", 1.0).unwrap(),
        j.f1("t", 2f64.sqrt()).unwrap(),
        j.f1("l", 3.0).unwrap(),
        j.f1("l", 2f64.sqrt()).unwrap(),
        j.f1("a", 0.5).unwrap(),
    );
    assert_eq!(r0.to_bits(), (ts + a5 + l3).to_bits(), "k2(0)");
    assert_eq!(r2.to_bits(), (t1 + a5 + ls).to_bits(), "k2(2)");
}

// ------------------------------------------------------------------ r1 B2: signalling-NaN inputs

const SNAN: u64 = 0x7ff0_0000_0000_0001;
const SNAN_B: u64 = 0x7ff4_0000_0000_0000;
const NSNAN: u64 = 0xfff4_0000_0000_0000;
const ONE: u64 = 0x3ff0_0000_0000_0000;

/// The pow rows: (x, y) -> CPython 3.14.7's `math.pow` / `**` answer (NaN inputs decided by CLASS).
fn snan_pow_rows() -> Vec<(u64, u64, u64)> {
    let nan = crm::splice::CANONICAL_NAN_F64;
    vec![
        (SNAN, 0, ONE),
        (SNAN, 1 << 63, ONE),
        (SNAN_B, 0, ONE),
        (NSNAN, 1 << 63, ONE),
        (ONE, SNAN, ONE),
        (ONE, NSNAN, ONE),
        (SNAN, 2.0f64.to_bits(), nan),
        (2.0f64.to_bits(), SNAN, nan),
        (SNAN, SNAN, nan),
    ]
}

const ALL12: &str = "import math\n\ndef p(x: float, y: float) -> float:\n    return math.pow(x, y)\n\ndef s(x: float, y: float) -> float:\n    return x ** y\n\ndef a2(y: float, x: float) -> float:\n    return math.atan2(y, x)\n\ndef o(x: float) -> float:\n    return math.exp(x) + math.log(x) + math.log2(x) + math.log10(x) + math.sin(x) + math.cos(x) + math.tan(x) + math.asin(x) + math.acos(x) + math.atan(x)\n";

#[test]
fn b2_snan_inputs_decide_by_class_on_the_wrapper_and_the_raw_entry() {
    let o = compile(ALL12);
    let fin = splice(
        &o.wasm,
        &Options {
            export_raw: crm::CRM_ROUTINES.iter().map(|s| s.to_string()).collect(),
            ..Default::default()
        },
    );
    verify(&fin).unwrap_or_else(|p| panic!("{p:?}"));
    let mut i = instantiate(&fin, false).unwrap();
    let nan = crm::splice::CANONICAL_NAN_F64;
    for (x, y, want) in snan_pow_rows() {
        for entry in ["p", "s", "__crm_pow"] {
            let got = i.f2(entry, f64::from_bits(x), f64::from_bits(y)).to_bits();
            assert_eq!(got, want, "{entry}({x:#x}, {y:#x})");
        }
    }
    for (y, x) in [(SNAN, ONE), (ONE, SNAN), (NSNAN, 0)] {
        assert_eq!(
            i.f2("a2", f64::from_bits(y), f64::from_bits(x)).to_bits(),
            nan
        );
        assert_eq!(
            i.f2("__crm_atan2", f64::from_bits(y), f64::from_bits(x))
                .to_bits(),
            nan
        );
    }
    for r in [
        "exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan",
    ] {
        for x in [SNAN, NSNAN] {
            let got = i
                .f1(&format!("__crm_{r}"), f64::from_bits(x))
                .unwrap()
                .to_bits();
            assert_eq!(got, nan, "{r}({x:#x})");
        }
    }
    assert_eq!(i.f1("o", f64::from_bits(SNAN)).unwrap().to_bits(), nan);
}

/// NC-C11b: the input canonicalization removed (`Mutant::NoInputCanon`): on this lane (wasmi, like
/// wasmtime, passes a signalling NaN's bits through unchanged) `pow(sNaN, 0)` is a NaN, not 1.0 -> RED,
/// and the publish gate refuses the mutant's wrappers by re-derivation.
#[test]
fn nc_c11b_the_uncanonicalized_wrapper_is_red() {
    let o = compile(ALL12);
    let bad = splice(
        &o.wasm,
        &Options {
            export_raw: vec!["pow".into()],
            mutant: Some(Mutant::NoInputCanon),
            ..Default::default()
        },
    );
    let mut b = instantiate(&bad, false).unwrap();
    let got = b.f2("__crm_pow", f64::from_bits(SNAN), 0.0);
    assert!(
        got.is_nan(),
        "NC-C11b: __crm_pow(sNaN, 0) must be RED (a NaN) without input canonicalization, got {got}"
    );
    // #493a A-M3b (the main bdc5b520 merge): `math.pow` / `**` are the A3 D5p cells, which decide every
    // NaN input BY CLASS (steps 1 / 2a / 2b) before the routine is called, so on `p` / `s` the wrapper
    // mutant is unobservable: they stay CPython's 1.0 (the wrapper's input canonicalization is defense in
    // depth there; the raw entry above keeps the control RED).
    for entry in ["p", "s"] {
        let got = b.f2(entry, f64::from_bits(SNAN), 0.0);
        assert_eq!(
            got.to_bits(),
            ONE,
            "{entry}(sNaN, 0): the D5p cell decides it, got {got}"
        );
    }
    let p = verify(&bad).unwrap_err();
    assert!(
        p.iter()
            .any(|x| x.contains("call-site wrapper of `cr_pow`")),
        "{p:?}"
    );
    assert!(
        p.iter().any(|x| x.contains("raw entry `__crm_pow`")),
        "{p:?}"
    );
}

/// The r1 floor of W-C6's heap+CORE-MATH corpus modules (set to the count at the r1 fix).
const WC6_HEAP_AND_CRM_FLOOR: usize = 7;

fn has_export(bytes: &[u8], name: &str) -> bool {
    wasmparser::Parser::new(0)
        .parse_all(bytes)
        .any(|p| match p {
            Ok(wasmparser::Payload::ExportSection(r)) => {
                r.into_iter().flatten().any(|e| e.name == name)
            }
            _ => false,
        })
}

/// #534 C6 (plan C3 "standalone-module mode", requirements §4.10 mechanism 1): the JS runtime's routine module of
/// each CRM routine has ZERO imports, exactly ONE export `__crm_<f>`, the notices section, passes the publish gate,
/// and computes the CR value (two pinned rows per routine against the same module family's spliced kernels).
#[test]
// asin(0.5) and acos(0.5) are correctly rounded values, one ulp ABOVE FRAC_PI_6 / FRAC_PI_3: they are not
// approximations of those constants, and using the constants would pin the wrong value
#[allow(clippy::approx_constant)]
fn c6_standalone_routine_modules_have_zero_imports_one_export_and_the_notices() {
    let rows: &[(&str, &[f64], f64)] = &[
        ("exp", &[1.0], std::f64::consts::E),
        ("log", &[2.0], std::f64::consts::LN_2),
        ("log2", &[8.0], 3.0),
        ("log10", &[1000.0], 3.0),
        ("sin", &[0.5], 0.479_425_538_604_203),
        ("cos", &[0.5], 0.877_582_561_890_372_8),
        ("tan", &[0.5], 0.546_302_489_843_790_5),
        ("asin", &[0.5], 0.523_598_775_598_298_9),
        ("acos", &[0.5], 1.047_197_551_196_597_9),
        ("atan", &[1.0], std::f64::consts::FRAC_PI_4),
        ("atan2", &[1.0, -1.0], 2.356_194_490_192_345),
        // the user's witness: node's host `3 ** -6` is 0.0013717421124828533; CR (= CPython) is ...531
        ("pow", &[3.0, -6.0], 0.001_371_742_112_482_853_1),
    ];
    assert_eq!(rows.len(), crm::CRM_ROUTINES.len());
    for (f, args, want) in rows {
        let fin = crm::standalone_module(f).unwrap_or_else(|e| panic!("{f}: {e}"));
        assert!(fin.imports().is_empty(), "{f}: {:?}", fin.imports());
        let mut exports = vec![];
        for p in wasmparser::Parser::new(0).parse_all(fin.bytes()) {
            if let wasmparser::Payload::ExportSection(r) = p.unwrap() {
                for e in r {
                    exports.push(e.unwrap().name.to_string());
                }
            }
        }
        assert_eq!(exports, vec![format!("__crm_{f}")], "{f}");
        let secs = sections(fin.bytes());
        assert!(
            secs.iter().any(|s| s == crm::NOTICES_SECTION),
            "{f}: {secs:?}"
        );
        assert!(secs.iter().any(|s| s == crm::MAP_SECTION), "{f}: {secs:?}");
        let mut i = instantiate(fin.bytes(), false).unwrap();
        let got = if args.len() == 1 {
            i.f1(&format!("__crm_{f}"), args[0]).unwrap()
        } else {
            i.f2(&format!("__crm_{f}"), args[0], args[1])
        };
        assert_eq!(got.to_bits(), want.to_bits(), "{f}{args:?}: {got:e}");
        // deterministic: the generator's `--check` byte-compares a second build
        assert_eq!(
            crm::standalone_module(f).unwrap().bytes(),
            fin.bytes(),
            "{f}"
        );
    }
    assert!(
        crm::standalone_module("powf").is_err(),
        "powf has no JS consumer (requirements §4.10)"
    );
    assert!(crm::standalone_module("sqrt").is_err());
}
