//! #515 / #445 (PLAN_445 §2 root fix, §4 validation) paired controls, driven in-crate through the
//! shipped codegen (`codegen_wasm`, or `emit_module` for a shape the #445-interim guard still
//! refuses) and run under wasmi (which validates every module on load). Each SPOT pins CPython's
//! outcome (the exception code, every list argument after the call) and is paired with a
//! `cfg(test)` mutant of `emit` that must turn it RED:
//!
//!   * `POST_CALL_CHECK_OFF`: no pending-error check after a user call → the #515 caller stores
//!     after the raise, and the `while g(xs, i) != 5` loop spins on the sentinel (bounded here by
//!     wasmi fuel: RED = out of fuel);
//!   * `RAISE_FALLTHROUGH_IN_TRY`: a raise inside a try only sets the code → the loop keeps
//!     running after the error (#445 E1);
//!   * `NESTED_TRY_RETURN`: an inner try's unmatched error `return`s past the outer handler;
//!   * `ERR_PROPAGATION_OFF`: the BASE lowering everywhere → the D5c(iii) gate re-engages as the
//!     fallback (and with `D5C_GATE_OFF` too, the caller stores past the raise).
//!
//! The shipped-path twins (pip `ServerKernel`, the js+wasm glue, direct wasmtime) are
//! `tests/pythscribe/test_err_propagation_515.py`, against a live CPython.

use pyths_hir::{analyze_module, exception_code, WasmFuncInfo};
use pyths_syntax::ast::StmtKind;
use pyths_types::types::{resolve_type, Type};

use crate::codegen_wasm;
use crate::emit::{
    WasmEmitter, ANN_SUBSCRIPT_DROP, ASSIGN_TARGET_BEFORE_RHS, AUG_DOUBLE_EVAL, D5C_GATE_OFF,
    ERR_PROPAGATION_OFF, NESTED_TRY_RETURN, POST_CALL_CHECK_OFF, RAISE_FALLTHROUGH_IN_TRY,
    STANDIN_TYPED_CHECK_OFF,
};

fn with_mutants<T>(
    ms: &[&'static std::thread::LocalKey<std::cell::Cell<bool>>],
    f: impl FnOnce() -> T,
) -> T {
    for m in ms {
        m.with(|c| c.set(true));
    }
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    for m in ms {
        m.with(|c| c.set(false));
    }
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

fn code(name: &str) -> i32 {
    exception_code(name).expect("builtin exception code")
}

/// #565: the code a compiler-GENERATED raise sets (its generated-raise table entry), as distinct from a user
/// `raise X`'s class code (`code`).
fn gen(site: pyths_hir::GenRaise) -> i32 {
    site.code()
}

#[derive(Clone, Debug, PartialEq)]
enum A {
    I(i64),
    F(f64),
    /// an int list param (8-byte elements), written back after the call
    L(Vec<i64>),
    /// a float list param
    LF(Vec<f64>),
    /// #515 r4: a 1-D `Array[int64, 1]` param (header `[dtype][ndim][shape0][pad]`, elements at
    /// 16), written back after the call
    Arr(Vec<i64>),
    /// #611: a 2-D C-contiguous `Array[int64, 2]` param of `cols` columns (header
    /// `[dtype][ndim=2][shape0=rows][shape1=cols]`, elements row-major at 16), written back
    Arr2(usize, Vec<i64>),
}

/// The observable outcome of one call: `Err(code)` or `Ok(raw value)`, plus every list param
/// read back after the call, or `Trap(message)` (out of fuel included).
#[derive(Debug, PartialEq)]
enum Out {
    Ok(i64, Vec<A>),
    Err(i32, Vec<A>),
    Trap(String),
}

const FUEL: u64 = 20_000_000;

fn run(wasm: &[u8], fname: &str, args: &[A]) -> Out {
    wasmparser::Validator::new()
        .validate_all(wasm)
        .expect("wasmparser: the module validates");
    let mut config = wasmi::Config::default();
    config.consume_fuel(true);
    let engine = wasmi::Engine::new(&config);
    let module = wasmi::Module::new(&engine, wasm).expect("valid module");
    let mut store = wasmi::Store::new(&engine, ());
    store.set_fuel(FUEL).unwrap();
    let mut linker = <wasmi::Linker<()>>::new(&engine);
    linker
        .func_wrap("math", "floor", |x: f64| x.floor())
        .unwrap();
    linker.func_wrap("math", "ceil", |x: f64| x.ceil()).unwrap();
    let inst = linker
        .instantiate(&mut store, &module)
        .expect("instantiate")
        .start(&mut store)
        .expect("start");
    let mem = inst.get_memory(&store, "memory").expect("memory export");
    let mut ptrs = Vec::new();
    let mut vals = Vec::new();
    for a in args {
        match a {
            A::I(v) => vals.push(wasmi::Val::I64(*v)),
            A::F(v) => vals.push(wasmi::Val::F64((*v).into())),
            A::Arr(_) | A::Arr2(..) => {
                let (xs, hdr) = match a {
                    A::Arr(xs) => (xs, [1i32, 1, xs.len() as i32, 0]),
                    A::Arr2(cols, xs) => (xs, [1i32, 2, (xs.len() / cols) as i32, *cols as i32]),
                    _ => unreachable!(),
                };
                let alloc = inst
                    .get_typed_func::<i32, i32>(&store, "__alloc")
                    .expect("an array-param module exports __alloc");
                let p = alloc.call(&mut store, 16 + 8 * xs.len() as i32).unwrap();
                let mut buf = Vec::new();
                for h in hdr {
                    buf.extend(h.to_le_bytes());
                }
                buf.extend(xs.iter().flat_map(|x| x.to_le_bytes()));
                mem.write(&mut store, p as usize, &buf).unwrap();
                ptrs.push((p, a.clone()));
                vals.push(wasmi::Val::I32(p));
            }
            A::L(_) | A::LF(_) => {
                let bytes: Vec<u8> = match a {
                    A::L(xs) => xs.iter().flat_map(|x| x.to_le_bytes()).collect(),
                    A::LF(xs) => xs.iter().flat_map(|x| x.to_le_bytes()).collect(),
                    _ => unreachable!(),
                };
                let n = bytes.len() / 8;
                let alloc = inst
                    .get_typed_func::<i32, i32>(&store, "__alloc")
                    .expect("a list-param module exports __alloc");
                let p = alloc.call(&mut store, 8 + bytes.len() as i32).unwrap();
                let mut buf = (n as i32).to_le_bytes().to_vec();
                buf.extend((n as i32).to_le_bytes());
                buf.extend(bytes);
                mem.write(&mut store, p as usize, &buf).unwrap();
                ptrs.push((p, a.clone()));
                vals.push(wasmi::Val::I32(p));
            }
        }
    }
    let f = inst.get_func(&store, fname).expect("export");
    let n_res = f.ty(&store).results().len();
    let mut res = vec![wasmi::Val::I32(0); n_res];
    if let Err(e) = f.call(&mut store, &vals, &mut res) {
        return Out::Trap(e.to_string());
    }
    let raw = match res.first() {
        None => 0,
        Some(wasmi::Val::I32(v)) => *v as i64,
        Some(wasmi::Val::I64(v)) => *v,
        Some(wasmi::Val::F64(v)) => f64::from(*v).to_bits() as i64,
        Some(other) => panic!("{other:?}"),
    };
    let lists: Vec<A> = ptrs
        .iter()
        .map(|(p, a)| {
            if let A::Arr(xs) | A::Arr2(_, xs) = a {
                let mut body = vec![0u8; xs.len() * 8];
                mem.read(&store, *p as usize + 16, &mut body).unwrap();
                let back = body
                    .chunks(8)
                    .map(|c| i64::from_le_bytes(<[u8; 8]>::try_from(c).unwrap()))
                    .collect();
                return match a {
                    A::Arr2(cols, _) => A::Arr2(*cols, back),
                    _ => A::Arr(back),
                };
            }
            let mut hdr = [0u8; 4];
            mem.read(&store, *p as usize, &mut hdr).unwrap();
            let n = i32::from_le_bytes(hdr) as usize;
            let mut body = vec![0u8; n * 8];
            mem.read(&store, *p as usize + 8, &mut body).unwrap();
            let words = body.chunks(8).map(|c| <[u8; 8]>::try_from(c).unwrap());
            match a {
                A::LF(_) => A::LF(words.map(f64::from_le_bytes).collect()),
                _ => A::L(words.map(i64::from_le_bytes).collect()),
            }
        })
        .collect();
    let err = inst
        .get_global(&store, "__err_code")
        .map(|g| match g.get(&store) {
            wasmi::Val::I32(v) => v,
            other => panic!("{other:?}"),
        })
        .unwrap_or(0);
    if err != 0 {
        Out::Err(err, lists)
    } else {
        Out::Ok(raw, lists)
    }
}

/// Compile through the shipped driver; `fname` must be admitted.
fn shipped(src: &str, fname: &str) -> Vec<u8> {
    let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
    assert!(
        out.compiled_functions.iter().any(|n| n == fname),
        "`{fname}` must be admitted: {:?}\n{src}",
        out.rejected_functions
    );
    out.wasm
}

#[test]
fn emitted_status_globals_follow_the_shared_layout() {
    use crate::status_globals::{status_globals, StatusGlobal};
    use wasmparser::{ExternalKind, Parser, Payload};

    for (layout, arg, result, body, needs_heap) in [
        ("scalar", "int", "int", "x << n", false),
        ("strings", "str", "str", "x[n]", true),
        ("lists", "list[int]", "int", "x[n] << n", true),
    ] {
        let src = format!("@wasm\ndef kernel(x: {arg}, n: int) -> {result}:\n    return {body}\n");
        let wasm = shipped(&src, "kernel");
        let mut actual = Vec::new();
        for payload in Parser::new(0).parse_all(&wasm) {
            if let Payload::ExportSection(exports) = payload.unwrap() {
                for export in exports {
                    let export = export.unwrap();
                    if matches!(export.name, "__err_code" | "__err_msg") {
                        assert_eq!(export.kind, ExternalKind::Global, "{layout}");
                        actual.push((export.name, export.index));
                    }
                }
            }
        }
        let expected: Vec<_> = status_globals(needs_heap, true)
            .filter_map(|(index, role)| match role {
                StatusGlobal::Heap => None,
                StatusGlobal::ErrorCode => Some(("__err_code", index)),
                StatusGlobal::ErrorMessage => Some(("__err_msg", index)),
            })
            .collect();
        assert_eq!(actual, expected, "{layout}");
        println!("{layout}: {actual:?}");
    }
}

fn admitted(src: &str) -> Vec<String> {
    let mut v = codegen_wasm(&pyths_parser::parse(src).unwrap()).compiled_functions;
    v.sort();
    v
}

/// Emit `fname` even when the #445-interim guard refuses it (its root-fixed lowering).
fn force_emit(src: &str, fname: &str) -> Vec<u8> {
    let module = pyths_parser::parse(src).expect("parse");
    let analysis = forced_analysis(&module, fname);
    WasmEmitter::new().emit_module(&module, &analysis)
}

/// The module analysis with `fname` forced ELIGIBLE (HIR admission bypassed).
pub(crate) fn forced_analysis(
    module: &pyths_syntax::ast::Module,
    fname: &str,
) -> pyths_hir::WasmAnalysis {
    let mut analysis = analyze_module(module);
    if !analysis.eligible.contains_key(fname) {
        let (idx, params, ret) = module
            .body
            .iter()
            .enumerate()
            .find_map(|(i, s)| match &s.kind {
                StmtKind::FuncDef {
                    name,
                    params,
                    return_type,
                    ..
                } if name == fname => Some((i, params.clone(), return_type.clone())),
                _ => None,
            })
            .expect("fn");
        let info = WasmFuncInfo {
            name: fname.to_string(),
            params: params
                .iter()
                .map(|p| {
                    let ty = p
                        .annotation
                        .as_ref()
                        .map(|a| resolve_type(a))
                        .unwrap_or(Type::Int);
                    (p.name.clone(), ty)
                })
                .collect(),
            return_type: ret.as_ref().map(resolve_type).unwrap_or(Type::NoneType),
            stmt_index: idx,
            str_kernel: false,
            str_locals: Vec::new(),
            str_ucd: Vec::new(),
            str_needs_codec: false,
            str_parse: Vec::new(),
        };
        analysis.eligible.insert(fname.to_string(), info);
        analysis.rejected.retain(|(n, _)| n != fname);
    }
    analysis
}

fn l(xs: &[i64]) -> A {
    A::L(xs.to_vec())
}

// ───────────────────────────── #515: the callee arm, outside any try ─────────────────────────────

const G: &str = "def g(xs: list[int], i: int) -> int:\n    if i > 100:\n        raise ValueError\n    return xs[i]\n\n";

/// The #515 issue repro, verbatim, and its partial-mutation twin. CPython: `f([1,2,3],[7,7,7])`
/// raises IndexError and never performs `out[0] = 99`; a store made BEFORE the raising call
/// stays (CPython lists are mutated in place).
const R515: &str = "def f(xs: list[int], out: list[int]) -> int:\n    v = g(xs, 10)\n    out[0] = 99\n    return v\n";
const R515P: &str = "def f(xs: list[int], out: list[int]) -> int:\n    out[1] = 5\n    v = g(xs, 10)\n    out[0] = 99\n    return v\n";
/// The hang: CPython raises IndexError at `g(xs, 3)`.
const HANG: &str = "def f(xs: list[int]) -> int:\n    i = 0\n    while g(xs, i) != 5:\n        i = i + 1\n    return i\n";

#[test]
fn spot_515_issue_repro_stops_at_the_call() {
    let ie = gen(pyths_hir::GenRaise::ListIndex);
    for (body, want_out) in [(R515, [7, 7, 7]), (R515P, [7, 5, 7])] {
        let src = format!("{G}{body}");
        let wasm = shipped(&src, "f");
        assert_eq!(
            run(&wasm, "f", &[l(&[1, 2, 3]), l(&[7, 7, 7])]),
            Out::Err(ie, vec![l(&[1, 2, 3]), l(&want_out)]),
            "{body}"
        );
        // in-bounds: no error, the store runs
        assert_eq!(
            run(
                &wasm,
                "f",
                &[l(&[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]), l(&[7, 7, 7])]
            ),
            Out::Ok(
                11,
                vec![
                    l(&[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]),
                    l(&[99, want_out[1], 7])
                ]
            )
        );
        // PAIRED CONTROL: the post-call check removed -> the caller stores 99 after the raise
        let red = with_mutants(&[&POST_CALL_CHECK_OFF], || shipped(&src, "f"));
        assert_eq!(
            run(&red, "f", &[l(&[1, 2, 3]), l(&[7, 7, 7])]),
            Out::Err(ie, vec![l(&[1, 2, 3]), l(&[99, want_out[1], 7])]),
            "POST_CALL_CHECK_OFF must go RED (the v0.2.9 store-after-raise): {body}"
        );
    }
}

#[test]
fn spot_515_hang_on_sentinel_raises_bounded() {
    let src = format!("{G}{HANG}");
    let wasm = shipped(&src, "f");
    assert_eq!(
        run(&wasm, "f", &[l(&[1, 2, 3])]),
        Out::Err(gen(pyths_hir::GenRaise::ListIndex), vec![l(&[1, 2, 3])])
    );
    assert_eq!(
        run(&wasm, "f", &[l(&[1, 5, 3])]),
        Out::Ok(1, vec![l(&[1, 5, 3])])
    );
    // PAIRED CONTROL: without the check the loop spins on the sentinel 0 (fuel-bounded)
    let red = with_mutants(&[&POST_CALL_CHECK_OFF], || shipped(&src, "f"));
    match run(&red, "f", &[l(&[1, 2, 3])]) {
        Out::Trap(m) => assert!(m.to_lowercase().contains("fuel"), "{m}"),
        other => panic!("POST_CALL_CHECK_OFF must hang (out of fuel), got {other:?}"),
    }
}

/// Every call-emission site of a user call, outside any try: each shape's continuation after a
/// raising `g(xs, 10)` must not run. `(source, args, CPython outcome)`; the list is `out`.
fn call_site_table() -> Vec<(&'static str, String, Vec<A>, Out)> {
    let ie = gen(pyths_hir::GenRaise::ListIndex);
    let xs = || l(&[1, 2, 3]);
    let o = || l(&[7, 7, 7]);
    let raised = |out: &[i64]| Out::Err(ie, vec![l(&[1, 2, 3]), l(out)]);
    let mk = |b: &str| format!("{G}def f(xs: list[int], out: list[int], i: int) -> int:\n{b}");
    vec![
        ("expr", mk("    v = g(xs, i) + 1\n    out[0] = v\n    return v\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("arg-of-call", mk("    v = g(xs, g(xs, i))\n    out[0] = v\n    return v\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("condition", mk("    if g(xs, i) > 0:\n        out[0] = 1\n    else:\n        out[0] = 2\n    return 0\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("bool-op", mk("    if i > 0 and g(xs, i) > 0:\n        out[0] = 1\n    out[1] = 4\n    return 0\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("if-expr", mk("    v = g(xs, i) if i > 0 else 0\n    out[0] = v\n    return v\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("for-body", mk("    for k in range(3):\n        out[k] = g(xs, i + k)\n    return 0\n"), vec![xs(), o(), A::I(1)], raised(&[2, 3, 7])),
        ("while-body", mk("    k = 0\n    while k < 3:\n        out[k] = g(xs, i + k)\n        k = k + 1\n    return 0\n"), vec![xs(), o(), A::I(1)], raised(&[2, 3, 7])),
        ("store-value", mk("    out[0] = g(xs, i)\n    return 0\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("store-index", mk("    out[g(xs, i)] = 1\n    out[0] = 5\n    return 0\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("augassign", mk("    out[0] += g(xs, i)\n    out[1] = 5\n    return 0\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("expr-stmt", mk("    g(xs, i)\n    out[0] = 5\n    return 0\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("assert", mk("    assert g(xs, i) > 0\n    out[0] = 5\n    return 0\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("tail", mk("    out[1] = 4\n    return g(xs, i)\n"), vec![xs(), o(), A::I(10)], raised(&[7, 4, 7])),
        ("transitive", format!("{G}def h(xs: list[int], i: int) -> int:\n    v = g(xs, i)\n    return v + 1\n\ndef f(xs: list[int], out: list[int], i: int) -> int:\n    v = h(xs, i)\n    out[0] = v\n    return v\n"), vec![xs(), o(), A::I(10)], raised(&[7, 7, 7])),
        ("raise-in-callee", mk("    v = g(xs, 200)\n    out[0] = v\n    return v\n"), vec![xs(), o(), A::I(0)], Out::Err(code("ValueError"), vec![l(&[1, 2, 3]), l(&[7, 7, 7])])),
    ]
}

#[test]
fn spot_515_every_call_site_stops_at_the_raise() {
    for (id, src, args, want) in call_site_table() {
        let wasm = shipped(&src, "f");
        assert_eq!(run(&wasm, "f", &args), want, "{id}\n{src}");
        if id == "tail" {
            // `return g(...)`: nothing of the caller runs after the call, so the check is not
            // load-bearing here (the D5c tail admission); the SPOT above still pins it
            continue;
        }
        // PAIRED CONTROL: the same site without the check runs its continuation on the
        // sentinel; its EXACT outcome is pinned (#515 r1: not merely "differs from CPython")
        let red = with_mutants(&[&POST_CALL_CHECK_OFF], || shipped(&src, "f"));
        let red_want = call_site_red(id);
        assert_ne!(red_want, want, "{id}: the pinned mutant outcome differs");
        assert_eq!(
            run(&red, "f", &args),
            red_want,
            "POST_CALL_CHECK_OFF must reproduce the pre-fix outcome at `{id}`\n{src}"
        );
    }
}

/// The exact outcome of each call site WITHOUT the post-call check (the v0.2.9 world): the callee
/// returns the sentinel 0 and the caller's continuation runs on it.
fn call_site_red(id: &str) -> Out {
    let ie = gen(pyths_hir::GenRaise::ListIndex);
    let r = |out: &[i64]| Out::Err(ie, vec![l(&[1, 2, 3]), l(out)]);
    match id {
        "expr" | "arg-of-call" | "transitive" => r(&[1, 7, 7]), // 0 + 1 stored
        "condition" => r(&[2, 7, 7]),                           // the else branch ran
        "bool-op" => r(&[7, 4, 7]),                             // the next statement ran
        "if-expr" | "store-value" => r(&[0, 7, 7]),             // the sentinel stored
        "for-body" | "while-body" => r(&[2, 3, 0]),             // the sentinel stored at k = 2
        "store-index" | "expr-stmt" => r(&[5, 7, 7]),           // out[0] = 5 ran
        "augassign" => r(&[7, 5, 7]),                           // out[1] = 5 ran
        // `assert g(..) > 0` on the sentinel: an AssertionError replaces the IndexError
        "assert" => Out::Err(code("AssertionError"), vec![l(&[1, 2, 3]), l(&[7, 7, 7])]),
        "raise-in-callee" => Out::Err(code("ValueError"), vec![l(&[1, 2, 3]), l(&[0, 7, 7])]),
        other => panic!("no pinned mutant outcome for `{other}`"),
    }
}

const H: &str = "def h(j: int) -> int:\n    a = [1, 2, 3]\n    if j > 100:\n        raise ValueError\n    return a[j]\n\n";

/// The closure arms: a raising lambda called directly and through `map`: the caller stops.
/// Lambdas and `map` are REFUSED at admission today (pinned below, so this can never silently
/// skip); the witness drives their emitted lowering through `force_emit` — the `call_indirect`
/// arms of `emit_user_call` — against CPython's outcome for the same program (`map` is lowered
/// eagerly, i.e. CPython's `list(map(...))`: IndexError at `h(10)`, `out` untouched).
#[test]
fn spot_515_closure_and_map_calls_stop_at_the_raise() {
    let ie = gen(pyths_hir::GenRaise::ListIndex);
    let cases = [
        ("closure", "def f(xs: list[int], out: list[int], i: int) -> int:\n    k = lambda j: h(j) + 1\n    v = k(i)\n    out[0] = v\n    return v\n", [1, 7, 7]),
        ("map", "def f(xs: list[int], out: list[int], i: int) -> int:\n    ys = map(lambda j: h(j), [0, i, 1])\n    out[0] = len(ys)\n    return 0\n", [3, 7, 7]),
        ("map-capture", "def f(xs: list[int], out: list[int], i: int) -> int:\n    ys = map(lambda j: xs[j], [0, i, 1])\n    out[0] = len(ys)\n    return 0\n", [3, 7, 7]),
    ];
    for (id, body, red_out) in cases {
        let src = format!("{G}{H}{body}");
        // the admission verdict is PINNED: if lambdas / map become admitted, this goes RED and
        // the shipped-path witness must replace the forced one
        assert!(
            !admitted(&src).iter().any(|n| n == "f"),
            "{id}: now admitted -- switch this witness to `shipped`"
        );
        let wasm = force_emit(&src, "f");
        let args = [l(&[1, 2, 3]), l(&[7, 7, 7]), A::I(10)];
        assert_eq!(
            run(&wasm, "f", &args),
            Out::Err(ie, vec![l(&[1, 2, 3]), l(&[7, 7, 7])]),
            "{id}"
        );
        let red = with_mutants(&[&POST_CALL_CHECK_OFF], || force_emit(&src, "f"));
        assert_eq!(
            run(&red, "f", &args),
            Out::Err(ie, vec![l(&[1, 2, 3]), l(&red_out)]),
            "{id} RED: the caller stores after the raising closure call"
        );
    }
}

// ───────────────────── #445: raise sites and calls inside a try (the dispatch) ─────────────────────

const X1: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 5\n    try:\n        x = a[n]\n    except IndexError:\n        pass\n    return x\n";
const E1: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    total = 0\n    i = 0\n    try:\n        while i < n:\n            total = total + a[i] + 1\n            i = i + 1\n    except IndexError:\n        return -total\n    return total\n";
const S1: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    out = [7, 7, 7]\n    try:\n        out[0] = a[n]\n    except IndexError:\n        return out[0]\n    return -1\n";
const S3: &str = "def g(n: int) -> int:\n    a = [1, 2, 3]\n    return a[n]\n\ndef f(n: int) -> int:\n    out = [7, 7, 7]\n    try:\n        out[0] = g(n)\n    except IndexError:\n        return out[0]\n    return -1\n";
const NESTED: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        try:\n            x = a[n]\n        except ValueError:\n            x = 1\n    except IndexError:\n        x = -1\n    return x\n";
const WTRUE: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    total = 0\n    i = 0\n    try:\n        while True:\n            total = total + a[i]\n            i = i + 1\n    except IndexError:\n        return total\n    return -1\n";
const CALL_LOOP: &str = "def g(n: int) -> int:\n    a = [1, 2, 3]\n    return a[n]\n\ndef f(n: int) -> int:\n    total = 0\n    try:\n        for i in range(n):\n            if i > 0:\n                total = total + g(i) * 10\n    except IndexError:\n        return -total\n    return total\n";
const HANDLER_RAISE: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        try:\n            x = a[n]\n        except IndexError:\n            x = a[n + 1]\n    except IndexError:\n        x = -7\n    return x\n";
const EXPR_SITE: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 100\n    try:\n        x = 10 // a[n] + (a[n] - 3) * 4611686018427387904\n    except IndexError:\n        x = -1\n    return x\n";

/// `(src, arg, CPython value)` for the in-try witnesses (none raises out of `f`).
fn in_try_table() -> Vec<(&'static str, &'static str, i64, i64)> {
    vec![
        ("X1 store-with-dummy", X1, 10, 5),
        ("E1 loop continues", E1, 5, -9),
        ("S1 out-buffer write", S1, 10, 7),
        ("S3 raising callee", S3, 10, 7),
        ("NESTED bypass", NESTED, 10, -1),
        ("while True", WTRUE, 0, 6),
        ("call in loop in try", CALL_LOOP, 5, -50),
        ("raise in handler -> outer", HANDLER_RAISE, 10, -7),
        ("mid-expression site", EXPR_SITE, 10, -1),
    ]
}

#[test]
fn spot_445_in_try_witnesses_equal_cpython() {
    for (id, src, n, want) in in_try_table() {
        let wasm = force_emit(src, "f");
        assert_eq!(
            run(&wasm, "f", &[A::I(n)]),
            Out::Ok(want, vec![]),
            "{id}\n{src}"
        );
    }
    // the normal path is unchanged
    assert_eq!(
        run(&force_emit(E1, "f"), "f", &[A::I(3)]),
        Out::Ok(9, vec![])
    );
    assert_eq!(
        run(&force_emit(NESTED, "f"), "f", &[A::I(1)]),
        Out::Ok(2, vec![])
    );
    assert_eq!(
        run(&force_emit(CALL_LOOP, "f"), "f", &[A::I(3)]),
        Out::Ok(50, vec![])
    );
}

/// Each mutant's EXACT outcome (#515 r1): the IndexError escapes `f` (CPython catches it in the
/// handler and returns the pinned value), not merely "some other outcome".
#[test]
fn nc_445_mutants_red() {
    // RAISE_FALLTHROUGH_IN_TRY: the site only sets the code (v0.2.9) -> E1 keeps looping on
    // the placeholder and never reaches the handler
    let red = with_mutants(&[&RAISE_FALLTHROUGH_IN_TRY], || force_emit(E1, "f"));
    assert_eq!(
        run(&red, "f", &[A::I(5)]),
        Out::Err(gen(pyths_hir::GenRaise::ListIndex), vec![]),
        "RAISE_FALLTHROUGH_IN_TRY RED"
    );
    let red = with_mutants(&[&RAISE_FALLTHROUGH_IN_TRY], || force_emit(X1, "f"));
    assert_eq!(
        run(&red, "f", &[A::I(10)]),
        Out::Err(gen(pyths_hir::GenRaise::ListIndex), vec![]),
        "RAISE_FALLTHROUGH_IN_TRY RED (X1)"
    );
    // NESTED_TRY_RETURN: the inner try's unmatched IndexError returns past the outer handler
    let red = with_mutants(&[&NESTED_TRY_RETURN], || force_emit(NESTED, "f"));
    assert_eq!(
        run(&red, "f", &[A::I(10)]),
        Out::Err(gen(pyths_hir::GenRaise::ListIndex), vec![]),
        "NESTED_TRY_RETURN RED"
    );
    // POST_CALL_CHECK_OFF inside a try: the placeholder is stored and the handler never runs
    let red = with_mutants(&[&POST_CALL_CHECK_OFF], || force_emit(S3, "f"));
    assert_eq!(
        run(&red, "f", &[A::I(10)]),
        Out::Err(gen(pyths_hir::GenRaise::ListIndex), vec![]),
        "POST_CALL_CHECK_OFF RED (S3)"
    );
}

// ───────────────────── D5c option (ii): the gate relaxed, kept as the fallback ─────────────────────

const INV: &str = "def inv(a: float) -> float:\n    return 1.0 / a\n\n";
const C18_1: &str =
    "def f(xs: list[float], a: float) -> None:\n    r = inv(a)\n    xs[0] = r + 1.0\n";
const C22_1: &str = "def f(out: list[float], a: float) -> None:\n    try:\n        out[0] = 1.0 / a\n    except ValueError:\n        pass\n";

#[test]
fn d5c_option_ii_admits_with_propagation_and_the_gate_is_the_fallback() {
    let zde = gen(pyths_hir::GenRaise::FloatDivZero); // `inv`'s `1.0 / a` (#565)
    for src in [format!("{INV}{C18_1}"), C22_1.to_string()] {
        let wasm = shipped(&src, "f");
        // CPython: ZeroDivisionError, the list untouched; a = 4.0 -> 1.25
        assert_eq!(
            run(&wasm, "f", &[A::LF(vec![7.5]), A::F(0.0)]),
            Out::Err(zde, vec![A::LF(vec![7.5])]),
            "{src}"
        );
        let want_ok = if src.contains("inv") { 1.25 } else { 0.25 };
        assert_eq!(
            run(&wasm, "f", &[A::LF(vec![7.5]), A::F(4.0)]),
            Out::Ok(0, vec![A::LF(vec![want_ok])])
        );
        // the fallback: without propagation the D5c(iii) gate refuses `f` again ...
        let got = with_mutants(&[&ERR_PROPAGATION_OFF], || admitted(&src));
        assert!(
            !got.iter().any(|n| n == "f"),
            "ERR_PROPAGATION_OFF: the gate refuses f: {got:?}"
        );
        // ... and is load-bearing there: gate off too -> admitted, and the placeholder is stored
        let red = with_mutants(&[&ERR_PROPAGATION_OFF, &D5C_GATE_OFF], || {
            shipped(&src, "f")
        });
        // the EXACT pre-fix outcome: the placeholder result is stored before the error surfaces
        // (`r + 1.0` with the sentinel r = 0.0 / the in-try `1.0 / a` placeholder inf)
        let red_out = if src.contains("inv") {
            1.0
        } else {
            f64::INFINITY
        };
        assert_eq!(
            run(&red, "f", &[A::LF(vec![7.5]), A::F(0.0)]),
            Out::Err(zde, vec![A::LF(vec![red_out])]),
            "ERR_PROPAGATION_OFF + D5C_GATE_OFF must go RED\n{src}"
        );
    }
}

// ───────────── #493b Mb1a: an array kernel takes the root-fix err lowering like any function ─────────────

#[test]
fn array_kernel_takes_the_root_fix_err_lowering() {
    let src = "def fk(a: Array[int64], n: int) -> int:\n    t = 0\n    try:\n        t = a[n]\n    except IndexError:\n        t = -1\n    return t\n";
    let module = pyths_parser::parse(src).unwrap();
    let analysis = analyze_module(&module);
    assert!(analysis.array_kernels.contains("fk"), "an array kernel");
    assert!(
        analysis.eligible.contains_key("fk"),
        "{:?}",
        analysis.rejected
    );
    let live = WasmEmitter::new().emit_module(&module, &analysis);
    let base = with_mutants(&[&ERR_PROPAGATION_OFF], || {
        WasmEmitter::new().emit_module(&module, &analysis)
    });
    assert_ne!(
        live, base,
        "an array kernel's emission is the PLAN_445 root-fix lowering, not BASE (the frozen \
         exemption is deleted)"
    );
}

// ─────────────── ONE helper: every user-call emission routes through `emit_user_call` ───────────────

/// The structural lint: in `emit.rs`, every `CallIndirect` instruction and the one direct call of
/// a module function (`func_indices`) are ARGUMENTS of `emit_user_call`, so no call site can emit
/// a user call without the pending-error check.
fn raw_user_calls(src: &str) -> Vec<usize> {
    let lines: Vec<&str> = src.lines().collect();
    let mut bad = Vec::new();
    for (i, ln) in lines.iter().enumerate() {
        let t = ln.trim_start();
        if t.starts_with("//") {
            continue;
        }
        let is_indirect = t.contains("Instruction::CallIndirect");
        let is_direct = t.contains("Instruction::Call(") && {
            // a direct call whose index came from `func_indices` in the lines just above
            lines[i.saturating_sub(6)..i]
                .iter()
                .any(|p| p.contains("func_indices.get("))
        };
        if (is_indirect || is_direct) && !t.contains("fn emit_user_call") {
            let wrapped = t.contains("self.emit_user_call(")
                || (i > 0 && lines[i - 1].trim_end().ends_with("self.emit_user_call("));
            if !wrapped {
                bad.push(i + 1);
            }
        }
    }
    bad
}

/// ADVISORY (#670): the gate is the emitted-module check (`pending_check`, run by `emit_module` in every build;
/// controls in `pending_check_controls`). This source scan only REPORTS raw call lines it can see; its own plants
/// below keep the report honest.
#[test]
fn every_user_call_routes_through_the_one_helper() {
    // A.4 A4-R: the str view lowerings (`$body` calls, the export wrapper) are an emitter child
    let src = concat!(include_str!("emit.rs"), include_str!("str_lower.rs"));
    let raw = raw_user_calls(src);
    if !raw.is_empty() {
        eprintln!("advisory: raw user-call lines (emit.rs ++ str_lower.rs): {raw:?}");
    }
    let wrapped = src.matches("self.emit_user_call(").count();
    assert!(
        wrapped >= 5,
        "the direct call, the closure call and map/filter/reduce: {wrapped}"
    );
    // PAIRED CONTROL: a planted raw call_indirect / direct user call is caught
    let planted = src.replacen(
        "        self.emit_user_call(\n            &Instruction::CallIndirect {",
        "        func.instruction(\n            &Instruction::CallIndirect {",
        1,
    );
    assert_ne!(planted, src, "the plant anchor exists");
    assert!(
        !raw_user_calls(&planted).is_empty(),
        "the lint must go RED on a raw call_indirect"
    );
    let planted = src.replacen(
        "self.emit_user_call(&Instruction::Call(idx), ctx, func);",
        "func.instruction(&Instruction::Call(idx));",
        1,
    );
    assert_ne!(planted, src, "the direct-call plant anchor exists");
    assert!(
        !raw_user_calls(&planted).is_empty(),
        "the lint must go RED on a raw direct call"
    );
}

/// The #515 admission DELTA (evidence, not a gate): over every `.ps` file listed (one path per
/// line) in `$ADMISSION_DELTA_LIST`, the functions admitted with propagation (HEAD) vs under
/// `ERR_PROPAGATION_OFF` (exactly the BASE err lowering, hence the BASE D5c(iii) verdicts).
/// `cargo test --release -p pyths_codegen_wasm --lib admission_delta -- --ignored --nocapture`
#[test]
#[ignore]
fn admission_delta_report() {
    let list = std::env::var("ADMISSION_DELTA_LIST").expect("ADMISSION_DELTA_LIST");
    let (mut files, mut gained, mut lost) = (0, Vec::new(), Vec::new());
    for path in std::fs::read_to_string(list)
        .unwrap()
        .lines()
        .filter(|l| !l.trim().is_empty())
    {
        let Ok(src) = std::fs::read_to_string(path.trim()) else {
            continue;
        };
        let Ok(module) = pyths_parser::parse(&src) else {
            continue;
        };
        let run = || std::panic::catch_unwind(|| codegen_wasm(&module).compiled_functions);
        let (Ok(head), Ok(base)) = (run(), with_mutants(&[&ERR_PROPAGATION_OFF], run)) else {
            continue;
        };
        files += 1;
        for f in head.iter().filter(|f| !base.contains(f)) {
            gained.push(format!("{path}::{f}"));
        }
        for f in base.iter().filter(|f| !head.contains(f)) {
            lost.push(format!("{path}::{f}"));
        }
    }
    println!(
        "ADMISSION DELTA over {files} modules: +{} admitted, -{} refused",
        gained.len(),
        lost.len()
    );
    for g in &gained {
        println!("  + {g}");
    }
    for l in &lost {
        println!("  - {l}");
    }
}

// ─────────────── #515 r1 (codex B1 / B2): the ASSIGNMENT evaluation order ───────────────
//
// D5c option (ii) admits a raising helper in a non-tail position, which reaches the assignment
// lowering's order. CPython: `t[i] = v` evaluates v, then t, then i, checks, stores (targets of a
// chain left to right, the value once); `t[i] op= v` evaluates t and i ONCE, loads t[i] (its
// IndexError first), evaluates v, stores; `t[i]: T = v` IS the store. Each row pins CPython's
// outcome and (where a pre-fix defect is observable) the EXACT outcome of the mutant world that
// restores it: `ASSIGN_TARGET_BEFORE_RHS`, `AUG_DOUBLE_EVAL` (both = the full pre-fix aug
// lowering), `ANN_SUBSCRIPT_DROP`.

const IDX: &str = "def index(out: list[int]) -> int:\n    out[0] = out[0] + 1\n    return 0\n\n";
const IDX99: &str = "def index(out: list[int]) -> int:\n    out[0] = 99\n    return 0\n\n";

fn lf(xs: &[f64]) -> A {
    A::LF(xs.to_vec())
}

type Mutants = &'static [&'static std::thread::LocalKey<std::cell::Cell<bool>>];

/// `(id, source, args, CPython outcome, Some((mutants, the mutant world's exact outcome)))`.
#[allow(clippy::type_complexity)]
fn order_table() -> Vec<(&'static str, String, Vec<A>, Out, Option<(Mutants, Out)>)> {
    // #565: `inv`'s `1.0 / a` is a float division cell; a store's out-of-range target is `list_ass_item`, a load's
    // (`xs[5] += ...` loads first) `list_item`
    let (zde, ie, ie_store) = (
        gen(pyths_hir::GenRaise::FloatDivZero),
        gen(pyths_hir::GenRaise::ListIndex),
        gen(pyths_hir::GenRaise::ListAssignIndex),
    );
    let fxa = "def f(xs: list[float], a: float) -> None:\n";
    let fxoa = "def f(xs: list[float], out: list[int], a: float) -> None:\n";
    let b1 = format!("{INV}{fxa}    xs[10] = inv(a)\n");
    let b1i = format!("{INV}{IDX99}{fxoa}    xs[index(out)] = inv(a)\n");
    let b2 = format!("{INV}{IDX}{fxoa}    xs[index(out)] += inv(a)\n");
    let chain = format!(
        "{IDX}def f(xs: list[int], out: list[int]) -> None:\n    xs[0] = xs[1] = index(out)\n"
    );
    let ann = format!("{INV}{IDX}{fxoa}    xs[index(out)]: float = inv(a)\n");
    vec![
        (
            "b1 rhs-raises-before-target-check",
            b1.clone(),
            vec![lf(&[7.5]), A::F(0.0)],
            Out::Err(zde, vec![lf(&[7.5])]),
            Some((
                &[&ASSIGN_TARGET_BEFORE_RHS],
                Out::Err(ie_store, vec![lf(&[7.5])]),
            )),
        ),
        (
            "b1 target-check-after-rhs",
            b1,
            vec![lf(&[7.5]), A::F(2.0)],
            Out::Err(ie_store, vec![lf(&[7.5])]),
            None,
        ),
        (
            "b1 index-call-never-runs",
            b1i.clone(),
            vec![lf(&[7.5]), l(&[7]), A::F(0.0)],
            Out::Err(zde, vec![lf(&[7.5]), l(&[7])]),
            Some((
                &[&ASSIGN_TARGET_BEFORE_RHS],
                Out::Err(zde, vec![lf(&[7.5]), l(&[99])]),
            )),
        ),
        (
            "b1 index-ok",
            b1i,
            vec![lf(&[7.5]), l(&[7]), A::F(2.0)],
            Out::Ok(0, vec![lf(&[0.5]), l(&[99])]),
            None,
        ),
        (
            "b2 aug-index-once (raising rhs)",
            b2.clone(),
            vec![lf(&[7.5]), l(&[0]), A::F(0.0)],
            Out::Err(zde, vec![lf(&[7.5]), l(&[1])]),
            Some((
                &[&AUG_DOUBLE_EVAL, &ASSIGN_TARGET_BEFORE_RHS],
                Out::Err(zde, vec![lf(&[7.5]), l(&[2])]),
            )),
        ),
        (
            "b2 aug-index-once",
            b2,
            vec![lf(&[7.5]), l(&[0]), A::F(2.0)],
            Out::Ok(0, vec![lf(&[8.0]), l(&[1])]),
            Some((&[&AUG_DOUBLE_EVAL], Out::Ok(0, vec![lf(&[8.0]), l(&[2])]))),
        ),
        (
            "aug load-before-rhs",
            format!("{INV}{fxa}    xs[5] += inv(a)\n"),
            vec![lf(&[1.0]), A::F(0.0)],
            Out::Err(ie, vec![lf(&[1.0])]),
            None,
        ),
        (
            "chain value-once",
            chain,
            vec![l(&[5, 5]), l(&[0])],
            Out::Ok(0, vec![l(&[0, 0]), l(&[1])]),
            Some((
                &[&ASSIGN_TARGET_BEFORE_RHS],
                Out::Ok(0, vec![l(&[0, 0]), l(&[2])]),
            )),
        ),
        (
            "chain targets-left-to-right",
            format!("{INV}{fxa}    xs[0] = xs[5] = inv(a)\n"),
            vec![lf(&[7.5]), A::F(2.0)],
            Out::Err(ie_store, vec![lf(&[0.5])]),
            None,
        ),
        (
            "ann-subscript is a store",
            ann.clone(),
            vec![lf(&[7.5]), l(&[0]), A::F(2.0)],
            Out::Ok(0, vec![lf(&[0.5]), l(&[1])]),
            Some((
                &[&ANN_SUBSCRIPT_DROP],
                Out::Ok(0, vec![lf(&[7.5]), l(&[0])]),
            )),
        ),
        (
            "ann-subscript rhs-raises",
            ann,
            vec![lf(&[7.5]), l(&[0]), A::F(0.0)],
            Out::Err(zde, vec![lf(&[7.5]), l(&[0])]),
            None,
        ),
    ]
}

#[test]
fn spot_515_r1_assignment_follows_cpython_order() {
    for (id, src, args, want, red) in order_table() {
        let wasm = shipped(&src, "f");
        assert_eq!(run(&wasm, "f", &args), want, "{id}\n{src}");
        if let Some((ms, red_want)) = red {
            assert_ne!(
                red_want, want,
                "{id}: the pinned mutant outcome differs from CPython's"
            );
            let red = with_mutants(ms, || shipped(&src, "f"));
            assert_eq!(
                run(&red, "f", &args),
                red_want,
                "{id}: the mutant world must reproduce the EXACT pre-fix outcome\n{src}"
            );
        }
    }
}

/// Every assignment target SHAPE, pinned: the admitted shapes are the `emit_store` arms; every
/// other shape is REFUSED at admission (the CPython / JS path runs it) — never the old silent
/// no-op store (`_ => {}`), which is how `t[i]: T = v` was dropped.
#[test]
fn spot_515_r1_target_shapes_are_lowered_or_refused() {
    let admitted_shapes = [
        (
            "name",
            "def f(a: float) -> float:\n    b = a\n    return b\n",
        ),
        (
            "list subscript",
            "def f(xs: list[float], a: float) -> None:\n    xs[0] = a\n",
        ),
        (
            "computed subscript",
            "def f(xs: list[float], i: int, a: float) -> None:\n    xs[i + 1] = a\n",
        ),
        (
            "chained names",
            "def f(a: float) -> float:\n    b = c = a\n    return b + c\n",
        ),
        (
            "chained subscripts",
            "def f(xs: list[float], a: float) -> None:\n    xs[0] = xs[1] = a\n",
        ),
        (
            "annotated subscript",
            "def f(xs: list[float], a: float) -> None:\n    xs[0]: float = a\n",
        ),
        (
            "aug subscript",
            "def f(xs: list[float], a: float) -> None:\n    xs[0] += a\n",
        ),
        (
            "aug name",
            "def f(a: float) -> float:\n    b = 1.0\n    b += a\n    return b\n",
        ),
    ];
    for (id, src) in admitted_shapes {
        assert!(
            admitted(src).iter().any(|n| n == "f"),
            "{id} must stay admitted\n{src}"
        );
    }
    let refused_shapes = [
        ("tuple unpack", "def f(xs: list[float], a: float) -> float:\n    t = (a, 2.0)\n    b, c = t\n    return b\n"),
        ("tuple unpack into a subscript", "def f(xs: list[float], a: float) -> float:\n    t = (a, 2.0)\n    xs[0], c = t\n    return c\n"),
        ("nested list subscript", "def f(m: list[list[float]], a: float) -> None:\n    m[0][0] = a\n"),
        ("subscript of a call result", "def g(xs: list[float]) -> list[float]:\n    return xs\n\ndef f(xs: list[float], a: float) -> None:\n    g(xs)[0] = a\n"),
        ("attribute", "def f(a: int) -> int:\n    b = a\n    b.real = 3\n    return b\n"),
        ("tuple element store", "def f(a: int) -> int:\n    t = (1, 2)\n    t[0] = a\n    return a\n"),
        ("str element store", "def f(s: str) -> str:\n    s[0] = 'a'\n    return s\n"),
        ("annotation-only subscript", "def f(xs: list[float], a: float) -> None:\n    xs[0]: float\n    xs[0] = a\n"),
    ];
    for (id, src) in refused_shapes.iter().chain(SUBEXPR_TARGETS.iter()) {
        assert!(
            !admitted(src).iter().any(|n| n == "f"),
            "{id} must be REFUSED (no ordered lowering)\n{src}"
        );
    }
}

// ─────────────── #515 r2: a store target's sub-expressions meet admission ───────────────

/// Store targets whose container/index hold an expression with NO WASM lowering. CPython
/// (`py -3.14`): `f([1, 2])` of the first returns 1 with xs == [1, 9]; before r2 WASM
/// returned 0 with xs == [9, 2] (the walrus lowered to a placeholder 0: wrong slot, lost
/// binding). Each must be REFUSED (the function stays on the CPython/JS path).
const SUBEXPR_TARGETS: [(&str, &str); 5] = [
    ("walrus in a store index", "def f(xs: list[int]) -> int:\n    i = 0\n    xs[(i := 1)] = 9\n    return i\n"),
    ("walrus in an aug-store index", "def f(xs: list[int]) -> int:\n    i = 0\n    xs[(i := 1)] += 9\n    return i\n"),
    ("walrus in an annotated-store index", "def f(xs: list[int]) -> int:\n    i = 0\n    xs[(i := 1)]: int = 9\n    return i\n"),
    ("walrus nested in a store index", "def f(xs: list[int], ys: list[int]) -> int:\n    i = 0\n    xs[ys[(i := 1)]] = 9\n    return i\n"),
    ("comprehension in a store index", "def f(xs: list[int], ys: list[int]) -> None:\n    xs[len([y for y in ys])] = 9\n"),
];

/// Layer 1 (admission): HIR itself refuses every SUBEXPR_TARGETS shape. RED if
/// `check_assign_target` stops running `check_expr` on the container/index.
#[test]
fn spot_515_r2_hir_checks_store_target_subexpressions() {
    for (id, src) in SUBEXPR_TARGETS {
        let analysis = analyze_module(&pyths_parser::parse(src).expect("parse"));
        assert!(
            !analysis.eligible.contains_key("f"),
            "{id}: HIR must refuse a store target whose sub-expression has no lowering\n{src}"
        );
        // r3 (review note 1): pin the REASON, so a different pass refusing `f` cannot keep
        // this row green after `check_assign_target` stops checking the sub-expressions.
        let want = if src.contains(":=") {
            "walrus operator is not supported"
        } else {
            "list comprehensions are not supported"
        };
        let got = analysis.rejected.iter().find(|(n, _)| n == "f");
        assert!(
            got.is_some_and(|(_, r)| r.contains(want)),
            "{id}: HIR must refuse for the sub-expression ({want:?}), got {got:?}\n{src}"
        );
    }
}

/// Layer 2 (emit): with HIR bypassed, an unlowerable expression reaching `emit_expr` is a
/// typed REFUSAL (drained to the fallback), never a placeholder constant. RED if the
/// emitter's catch-all goes back to pushing a value.
#[test]
fn spot_515_r2_emitter_refuses_an_unlowered_expression() {
    for (id, src) in SUBEXPR_TARGETS {
        let module = pyths_parser::parse(src).expect("parse");
        let analysis = forced_analysis(&module, "f");
        let mut e = WasmEmitter::new();
        let _ = e.emit_module(&module, &analysis);
        let rej = e.take_typed_rejections();
        assert!(
            rej.iter()
                .any(|(n, r)| n == "f" && r.contains("no WASM lowering")),
            "{id}: the emitter must refuse, not emit a placeholder; rejections = {rej:?}\n{src}"
        );
    }
}

// ─────────────── #515 r3: no admitted construct lowers to a placeholder ───────────────
//
// The emitter arms that had NO lowering for a construct and pushed a stand-in constant (or
// skipped a whole loop) instead: `range(...)` used as a value, `len` of a non-container, a
// `for` over a value that is neither a builtin `range(...)` call nor a list, a subscript of a
// non-container. Each row pins CPython 3.14's outcome for `f(*args)` (`py -3.14`) and the
// ADMISSION layer that must refuse it, by its reason (so a different pass refusing cannot keep
// the row green). Layer 2 re-emits each row with admission bypassed (HIR via
// `forced_analysis`, the typed stand-in check via `STANDIN_TYPED_CHECK_OFF`): the emitter
// itself must refuse, never push a placeholder.

/// The admission reason fragments (one per refusing rule; the typed rules carry a tag the
/// emitter-layer refusals of the same construct do not, so the pin tells the layers apart).
const R_RANGE: &str = "only as a `for` iterable";
const R_LEN: &str = "[515 stand-in] `len` of a non-container";
const R_FOR: &str = "[515 stand-in] a `for` over a value that is neither";
const R_SUB: &str = "[515 stand-in] a subscript of a non-container";
/// HIR's `shadowed_for_iter` (#491) already refuses a `for` over a user call.
const R_SHADOW_ITER: &str = "shadowing a builtin iterator";

type Probe = (
    &'static str,
    &'static str,
    &'static [A],
    &'static str,
    &'static str,
);

/// (id, source, args, CPython 3.14 outcome of `f(*args)`, admission reason).
const STANDIN_PROBES: [Probe; 17] = [
    ("range bound to a name, then len", "def f(n: int) -> int:\n    x = range(n)\n    return len(x)\n", &[A::I(4)], "4", R_RANGE),
    ("range bound to a name, then iterated", "def f(n: int) -> int:\n    y = range(n)\n    k = 0\n    for i in y:\n        k = k + i\n    return k\n", &[A::I(4)], "6", R_RANGE),
    ("len of a range call", "def f(n: int) -> int:\n    return len(range(n))\n", &[A::I(4)], "4", R_RANGE),
    ("range as a conditional-expression test", "def f(n: int) -> int:\n    return 3 if range(n) else 4\n", &[A::I(2)], "3", R_RANGE),
    ("range as an if test", "def f(n: int) -> int:\n    if range(n):\n        return 1\n    return 0\n", &[A::I(3)], "1", R_RANGE),
    ("range as an operand", "def f(n: int) -> int:\n    k = 0\n    k = k + range(3)\n    return k\n", &[A::I(3)], "TypeError", R_RANGE),
    ("range as a user-call argument", "def g(x: int) -> int:\n    return x + 1\n\ndef f(n: int) -> int:\n    return g(range(n))\n", &[A::I(3)], "TypeError", R_RANGE),
    ("len of an int", "def f(n: int) -> int:\n    return len(n)\n", &[A::I(4)], "TypeError", R_LEN),
    ("len of a float", "def f(x: float) -> int:\n    return len(x)\n", &[A::F(2.5)], "TypeError", R_LEN),
    ("len of an int expression", "def f(n: int) -> int:\n    return len(n + 1)\n", &[A::I(4)], "TypeError", R_LEN),
    ("len of a bool", "def f(n: int) -> int:\n    return len(n > 1)\n", &[A::I(4)], "TypeError", R_LEN),
    ("for over an int", "def f(n: int) -> int:\n    k = 0\n    for i in n:\n        k = k + 1\n    return k\n", &[A::I(4)], "TypeError", R_FOR),
    ("for over a user call returning an int", "def g(n: int) -> int:\n    return n\n\ndef f(n: int) -> int:\n    k = 0\n    for i in g(n):\n        k = k + 1\n    return k\n", &[A::I(4)], "TypeError", R_SHADOW_ITER),
    ("for over abs()", "def f(n: int) -> int:\n    k = 0\n    for i in abs(n):\n        k = k + 1\n    return k\n", &[A::I(4)], "TypeError", R_FOR),
    ("subscript of an int", "def f(n: int) -> int:\n    return n[0]\n", &[A::I(4)], "TypeError", R_SUB),
    ("subscript of a float", "def f(x: float) -> float:\n    y = x[0]\n    return 1.0\n", &[A::F(2.5)], "TypeError", R_SUB),
    ("subscript of an int as a test", "def f(n: int) -> int:\n    if n[0]:\n        return 1\n    return 0\n", &[A::I(4)], "TypeError", R_SUB),
];

/// The adjacent arm found by the r3 audit: a scalar-only operation applied to a CONTAINER, which
/// operated on the value's heap pointer (the pointer stood in for a number). Admitted before r3
/// (`pyths compile --verbose`): `-xs` / `+xs` / `~xs` returned 1, `abs(xs) == xs` and `xs < 3`
/// compared pointers, `math.sqrt(xs)` took the sqrt of the address. (id, source, CPython 3.14
/// outcome of `f([1, 2])`, admission reason.)
const R_PTR: &str = "[515 stand-in] a container value used as a number";
const STANDIN_PTR_PROBES: [(&str, &str, &str, &str); 6] = [
    (
        "negation of a list",
        "def f(xs: list[int]) -> int:\n    k = -xs\n    return 1\n",
        "TypeError",
        R_PTR,
    ),
    (
        "unary plus of a list",
        "def f(xs: list[int]) -> int:\n    k = +xs\n    return 1\n",
        "TypeError",
        R_PTR,
    ),
    (
        "bitwise not of a list",
        "def f(xs: list[int]) -> int:\n    k = ~xs\n    return 1\n",
        "TypeError",
        R_PTR,
    ),
    (
        "abs of a list, compared",
        "def f(xs: list[int]) -> int:\n    return 1 if abs(xs) == xs else 0\n",
        "TypeError",
        R_PTR,
    ),
    (
        "a list ordered against an int",
        "def f(xs: list[int]) -> int:\n    return 1 if xs < 3 else 0\n",
        "TypeError",
        R_PTR,
    ),
    (
        "math.sqrt of a list",
        "import math\n\ndef f(xs: list[int]) -> int:\n    k = math.sqrt(xs)\n    return 1\n",
        "TypeError",
        R_PTR,
    ),
];

/// Kernels that must STAY admitted (the fix must not cost a real range/list/len/subscript use).
const STANDIN_ADMITTED: [(&str, &str); 9] = [
    ("for over range(n)", "def f(n: int) -> int:\n    k = 0\n    for i in range(n):\n        k = k + i\n    return k\n"),
    ("for over range(a, b)", "def f(a: int, b: int) -> int:\n    k = 0\n    for i in range(a, b):\n        k = k + i\n    return k\n"),
    ("for over range(a, b, s), descending", "def f(n: int) -> int:\n    k = 0\n    for i in range(n - 1, -1, -1):\n        k = k * 2 + i\n    return k\n"),
    ("nested range loops", "def f(n: int) -> int:\n    k = 0\n    for i in range(n):\n        for j in range(i):\n            k = k + j\n    return k\n"),
    ("range(len(xs)) over a list", "def f(xs: list[int]) -> int:\n    k = 0\n    for i in range(len(xs)):\n        k = k + xs[i]\n    return k\n"),
    ("for over a list", "def f(xs: list[float]) -> float:\n    s = 0.0\n    for x in xs:\n        s = s + x\n    return s\n"),
    ("len of a list", "def f(xs: list[int]) -> int:\n    return len(xs)\n"),
    ("len of a 1-D array", "def f(a: Array[float64, 1]) -> int:\n    return len(a)\n"),
    ("list subscript", "def f(xs: list[int], i: int) -> int:\n    return xs[i] + len(xs)\n"),
];

fn rejection_of(src: &str, fname: &str) -> Option<String> {
    codegen_wasm(&pyths_parser::parse(src).unwrap())
        .rejected_functions
        .into_iter()
        .find(|(n, _)| n == fname)
        .map(|(_, r)| r)
}

/// Layer 1 (admission): every stand-in probe is REFUSED, by the rule and reason pinned in its
/// row; every real kernel stays admitted. RED if the HIR range-position rule or the typed
/// stand-in check is reverted (the row is then admitted, or refused only by the emitter).
#[test]
fn spot_515_r3_standins_refused_at_admission() {
    let rows = STANDIN_PROBES
        .iter()
        .map(|(id, src, _, cpy, reason)| (*id, *src, *cpy, *reason))
        .chain(STANDIN_PTR_PROBES);
    for (id, src, cpy, reason) in rows {
        assert!(
            !admitted(src).iter().any(|n| n == "f"),
            "{id} (CPython: {cpy}) must be REFUSED, never lowered to a placeholder\n{src}"
        );
        let got = rejection_of(src, "f").unwrap_or_default();
        assert!(
            got.contains(reason),
            "{id}: refused by the wrong layer; want a reason containing {reason:?}, got {got:?}\n{src}"
        );
    }
    for (id, src) in STANDIN_ADMITTED {
        assert!(
            admitted(src).iter().any(|n| n == "f"),
            "{id} must stay admitted: {:?}\n{src}",
            rejection_of(src, "f")
        );
    }
}

/// Layer 2 (emit): with BOTH admission layers bypassed, each probe reaching the emitter is a
/// typed REFUSAL (drained to the fallback), never a placeholder. RED if any of the emitter's
/// stand-in arms goes back to pushing a value (or skipping the loop).
/// #515 r4 (review note): each row pinned to ITS OWN emitter arm's reason (a generic "no WASM
/// lowering" substring passed whichever arm refused). Same order as `STANDIN_PROBES` then
/// `STANDIN_PTR_PROBES`.
const E_RANGE: &str = "`range(...)` used as a value has no WASM lowering";
const E_FOR: &str = "a `for` over a value that is neither a builtin `range(...)` call nor a list has no WASM lowering";
const E_SUB: &str = "a subscript of a non-container value has no WASM lowering";
const STANDIN_EMIT_ARMS: [&str; 23] = [
    E_RANGE,
    E_RANGE,
    // `len(range(n))`: `len`'s arm refuses first (`range(...)` types as an int there)
    "`len` of a I64 value has no WASM lowering",
    E_RANGE,
    E_RANGE,
    E_RANGE,
    E_RANGE,
    "`len` of a I64 value has no WASM lowering",
    "`len` of a F64 value has no WASM lowering",
    "`len` of a I64 value has no WASM lowering",
    "`len` of a I32 value has no WASM lowering",
    E_FOR,
    E_FOR,
    E_FOR,
    E_SUB,
    E_SUB,
    E_SUB,
    "[515 op-table] unary `-` of a list has no WASM lowering",
    "[515 op-table] unary `+` of a list has no WASM lowering",
    "[515 op-table] unary `~` of a list has no WASM lowering",
    "`abs` of a container value (a heap pointer) has no WASM lowering",
    "[515 op-table] `<` of (list, int) has no WASM lowering",
    "a conversion between a container value (a heap pointer) and a number has no WASM lowering",
];

/// The FIRST emit-time refusal of `f` with every admission layer bypassed (HIR via
/// `forced_analysis`, the typed stand-in check, the operator table at admission).
fn first_emit_refusal(src: &str) -> Option<String> {
    let module = pyths_parser::parse(src).expect("parse");
    let analysis = forced_analysis(&module, "f");
    crate::emit::EMIT_REFUSAL_LOG.with(|l| l.borrow_mut().clear());
    with_mutants(&[&STANDIN_TYPED_CHECK_OFF, &OP_TABLE_ADMISSION_OFF], || {
        let mut e = WasmEmitter::new();
        let _ = e.emit_module(&module, &analysis);
    });
    crate::emit::EMIT_REFUSAL_LOG.with(|l| {
        l.borrow()
            .iter()
            .find(|(n, _)| n == "f")
            .map(|(_, r)| r.clone())
    })
}

#[test]
fn spot_515_r3_emitter_refuses_every_standin() {
    let rows: Vec<(&str, &str)> = STANDIN_PROBES
        .iter()
        .map(|(id, src, ..)| (*id, *src))
        .chain(STANDIN_PTR_PROBES.iter().map(|(id, src, ..)| (*id, *src)))
        .collect();
    assert_eq!(rows.len(), STANDIN_EMIT_ARMS.len());
    let mut bad = Vec::new();
    for ((id, src), arm) in rows.iter().zip(STANDIN_EMIT_ARMS) {
        let got = first_emit_refusal(src);
        if !got.as_deref().is_some_and(|g| g.contains(arm)) {
            bad.push(format!(
                "{id}: first emit refusal {got:?}, want its arm {arm:?}"
            ));
        }
    }
    assert!(
        bad.is_empty(),
        "the emitter must refuse each stand-in by ITS arm: {bad:#?}"
    );
}

/// Review note 3: an emit-time refusal inside a LAMBDA body is recorded against the enclosing
/// top-level function (the one `demote` can move to the fallback), never `<lambda N>` (not in
/// `eligible`: `demote` would no-op and the module holding the `unreachable` could ship).
/// Unreachable through admission today (HIR refuses lambdas), so driven with admission
/// bypassed. RED if `refuse_at_emit` goes back to recording `cur_func`.
#[test]
fn spot_515_r3_lambda_body_refusal_names_the_enclosing_function() {
    let src = "def f(n: int) -> int:\n    g = lambda x: len(x)\n    return g(n)\n";
    let module = pyths_parser::parse(src).expect("parse");
    let analysis = forced_analysis(&module, "f");
    let rej = with_mutants(&[&STANDIN_TYPED_CHECK_OFF], || {
        let mut e = WasmEmitter::new();
        let _ = e.emit_module(&module, &analysis);
        e.take_typed_rejections()
    });
    assert!(
        rej.iter()
            .any(|(n, r)| n == "f" && r.contains("no WASM lowering")),
        "the lambda-body refusal must name `f`: {rej:?}"
    );
    assert!(
        !rej.iter().any(|(n, _)| n.starts_with("<lambda")),
        "no refusal may name a lambda (demote cannot act on it): {rej:?}"
    );
}

/// Admission snapshot for a before/after delta: every admitted `path::function` over the
/// modules listed in `ADMISSION_DELTA_LIST` (absolute paths), written to `ADMISSION_DUMP_OUT`.
/// `cargo test --release -p pyths_codegen_wasm --lib admission_dump -- --ignored --nocapture`
#[test]
#[ignore]
fn admission_dump() {
    let list = std::env::var("ADMISSION_DELTA_LIST").expect("ADMISSION_DELTA_LIST");
    let out_path = std::env::var("ADMISSION_DUMP_OUT").expect("ADMISSION_DUMP_OUT");
    let (mut files, mut lines) = (0, Vec::new());
    for path in std::fs::read_to_string(list)
        .unwrap()
        .lines()
        .filter(|l| !l.trim().is_empty())
    {
        let Ok(src) = std::fs::read_to_string(path.trim()) else {
            continue;
        };
        let Ok(module) = pyths_parser::parse(&src) else {
            continue;
        };
        let Ok(out) = std::panic::catch_unwind(|| codegen_wasm(&module)) else {
            lines.push(format!("{}::<panic>", path.trim()));
            continue;
        };
        files += 1;
        for f in out.compiled_functions {
            lines.push(format!("{}::{f}", path.trim()));
        }
    }
    lines.sort();
    std::fs::write(&out_path, lines.join("\n") + "\n").unwrap();
    println!(
        "ADMISSION DUMP: {files} modules, {} admitted functions",
        lines.len()
    );
}

/// Reachability evidence (not a gate): each probe's admission and, when admitted, its outcome
/// under wasmi next to CPython's. Run on a pre-fix tree to show the silent-wrong values:
/// `cargo test --release -p pyths_codegen_wasm --lib standin_probe_report -- --ignored --nocapture`
#[test]
#[ignore]
fn standin_probe_report() {
    for (id, src, args, cpy, _) in STANDIN_PROBES {
        let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
        if out.compiled_functions.iter().any(|n| n == "f") {
            println!(
                "ADMITTED  {id}: CPython {cpy} / WASM {:?}",
                run(&out.wasm, "f", args)
            );
        } else {
            let r = out.rejected_functions.iter().find(|(n, _)| n == "f");
            println!("refused   {id}: {:?}", r.map(|(_, r)| r));
        }
    }
}

// ─────────────── #515 r4: the operator class as ONE table (crate::opcells) ───────────────
//
// r3's review found `~2.5` → 2.5, `x & 1` (3.0) → 1.0, `k <<= n` → 2.0, `n @ 2` → 2, `n @= 2`,
// `x @ x`, `(n>0) @ (n>1)` ADMITTED (CPython: TypeError for every one): the emitter's operator
// primitives had `_ => {}` / identity arms. r4 routes admission and emission through ONE table;
// these controls pin (1) the reviewed witnesses to their table rows at BOTH layers, (2) the
// table's agreement with the emitter over EVERY operator x {bool, int, float} pair, on the live
// AND the frozen lane, (3) single evaluation of `abs` / `min` / `max` arguments, (4) the drain's
// fail-closed invariant.

use crate::emit::{
    ABS_TRIPLE_EVAL, OP_TABLE_ADMISSION_OFF, OP_TABLE_EMIT_OFF, REFUSAL_OWNER_CUR_FUNC,
};
use crate::opcells::{no_lowering_reason, op_cell, OpSite, Opnd, BINARY_OPS, UNARY_OPS};
use pyths_syntax::operators::{BinOp, UnaryOp};

type Witness = (&'static str, &'static str, OpSite, Opnd, Option<Opnd>);

/// (id, source, the table row that must refuse it).
fn r4_witnesses() -> Vec<Witness> {
    use Opnd::{Bool, Float, Int};
    let b = |op| OpSite::Binary(op);
    vec![
        (
            "~ of a float",
            "def f(x: float) -> float:\n    k = ~x\n    return 1.0\n",
            OpSite::Unary(UnaryOp::BitNot),
            Float,
            None,
        ),
        (
            "float & int",
            "def f(x: float) -> float:\n    return x & 1\n",
            b(BinOp::BitAnd),
            Float,
            Some(Int),
        ),
        (
            "float <<= int",
            "def f(k: float, n: int) -> float:\n    k <<= n\n    return k\n",
            b(BinOp::ShiftLeft),
            Float,
            Some(Int),
        ),
        (
            "int @ int",
            "def f(n: int) -> int:\n    return n @ 2\n",
            b(BinOp::MatMul),
            Int,
            Some(Int),
        ),
        (
            "int @= int",
            "def f(n: int) -> int:\n    n @= 2\n    return n\n",
            b(BinOp::MatMul),
            Int,
            Some(Int),
        ),
        (
            "float @ float",
            "def f(x: float) -> float:\n    return x @ x\n",
            b(BinOp::MatMul),
            Float,
            Some(Float),
        ),
        (
            "bool @ bool",
            "def f(n: int) -> int:\n    return (n > 0) @ (n > 1)\n",
            b(BinOp::MatMul),
            Bool,
            Some(Bool),
        ),
        (
            "float ^ float",
            "def f(x: float, y: float) -> float:\n    return x ^ y\n",
            b(BinOp::BitXor),
            Float,
            Some(Float),
        ),
        (
            "int >> float",
            "def f(n: int, y: float) -> int:\n    k = n >> y\n    return 1\n",
            b(BinOp::ShiftRight),
            Int,
            Some(Float),
        ),
        (
            "list[0] |= float",
            "def f(xs: list[float], y: float) -> float:\n    xs[0] |= y\n    return xs[0]\n",
            b(BinOp::BitOr),
            Float,
            Some(Float),
        ),
        (
            "float @ inside a compare",
            "def f(x: float) -> int:\n    return 1 if x @ x > 0.0 else 0\n",
            b(BinOp::MatMul),
            Float,
            Some(Float),
        ),
    ]
}

/// Layer 1: every witness is REFUSED at ADMISSION with its own row's reason (exact string),
/// through the SHIPPED driver. The emitter's table gate is switched off (`OP_TABLE_EMIT_OFF`) so
/// the row reason can only come from admission (with admission ALSO off, the primitive's
/// `[515 op-primitive]` reason answers instead: the paired control).
fn r4_admission_mismatches() -> Vec<String> {
    with_mutants(&[&OP_TABLE_EMIT_OFF], r4_admission_mismatches_inner)
}

fn r4_admission_mismatches_inner() -> Vec<String> {
    let mut bad = Vec::new();
    for (id, src, site, l, r) in r4_witnesses() {
        let want = no_lowering_reason(site, l, r);
        if admitted(src).iter().any(|n| n == "f") {
            bad.push(format!("{id}: ADMITTED (CPython: TypeError)"));
            continue;
        }
        let got = rejection_of(src, "f").unwrap_or_default();
        if got != want {
            bad.push(format!(
                "{id}: refused by {got:?}, want the row reason {want:?}"
            ));
        }
    }
    bad
}

#[test]
fn spot_515_r4_operator_witnesses_refused_at_admission() {
    let bad = r4_admission_mismatches();
    assert!(bad.is_empty(), "{bad:#?}");
}

/// Paired control: the table skipped at admission, no witness is refused by its admission row
/// (each is demoted only by a primitive's refuse arm).
#[test]
fn nc_515_r4_admission_table_off_goes_red() {
    let bad = with_mutants(&[&OP_TABLE_ADMISSION_OFF], r4_admission_mismatches);
    assert_eq!(
        bad.len(),
        r4_witnesses().len(),
        "every witness must go RED: {bad:#?}"
    );
    assert!(
        bad.iter().all(|b| b.contains("[515 op-primitive]")),
        "{bad:#?}"
    );
}

/// Layer 2 (forced emit): HIR bypassed AND the admission table off, the EMITTER refuses each
/// witness with exactly its row's reason (the same table), never an instruction-less arm.
fn r4_emit_mismatches() -> Vec<String> {
    let mut bad = Vec::new();
    for (id, src, site, l, r) in r4_witnesses() {
        let want = no_lowering_reason(site, l, r);
        let module = pyths_parser::parse(src).expect("parse");
        let analysis = forced_analysis(&module, "f");
        crate::emit::EMIT_REFUSAL_LOG.with(|l| l.borrow_mut().clear());
        with_mutants(&[&OP_TABLE_ADMISSION_OFF], || {
            let mut e = WasmEmitter::new();
            let _ = e.emit_module(&module, &analysis);
        });
        // The FIRST operator arm that fired for `f` (an orthogonal refusal cannot mask it).
        let arm = crate::emit::EMIT_REFUSAL_LOG.with(|l| {
            l.borrow()
                .iter()
                .find(|(n, r)| n == "f" && r.contains("[515 op-"))
                .map(|(_, r)| r.clone())
        });
        if arm.as_deref() != Some(want.as_str()) {
            bad.push(format!("{id}: emit refusal {arm:?}, want {want:?}"));
        }
    }
    bad
}

#[test]
fn spot_515_r4_emitter_refuses_each_witness_by_its_row() {
    let bad = r4_emit_mismatches();
    assert!(bad.is_empty(), "{bad:#?}");
}

/// Paired control: the emitter's table gate reverted (`OP_TABLE_EMIT_OFF`): the witnesses reach
/// the operator primitives, whose own refuse arms answer with a DIFFERENT pinned reason — the
/// per-row pin sees the arm change (RED), and no witness is emitted without a refusal.
#[test]
fn nc_515_r4_emit_table_off_goes_red() {
    let bad = with_mutants(&[&OP_TABLE_EMIT_OFF], r4_emit_mismatches);
    assert_eq!(
        bad.len(),
        r4_witnesses().len(),
        "every witness row must go RED: {bad:#?}"
    );
    assert!(
        bad.iter().all(|b| b.contains("[515 op-primitive]")),
        "with the gate off, the PRIMITIVE's refuse arm must answer (never an instruction-less \
         fallback): {bad:#?}"
    );
}

/// The probe of one table row, as a function over params `a: L` (and `b: R`); `array_lane` adds
/// an unused `Array[int64, 1]` param (the array-kernel lane: #493b Mb1a, the same lowering).
fn r4_probe(site: OpSite, l: Opnd, r: Option<Opnd>, aug: bool, array_lane: bool) -> String {
    let arr = if array_lane {
        ", arr: Array[int64, 1]"
    } else {
        ""
    };
    let sym = crate::opcells::op_symbol(site);
    let (lt, rt) = (l.name(), r.map(|r| r.name()).unwrap_or(""));
    match site {
        OpSite::Unary(_) => format!("def f(a: {lt}{arr}) -> int:\n    k = {sym} a\n    return 1\n"),
        OpSite::Binary(BinOp::And | BinOp::Or) => format!(
            "def f(a: {lt}, b: {rt}{arr}) -> int:\n    if a {sym} b:\n        return 1\n    return 0\n"
        ),
        OpSite::Binary(_) if aug => {
            format!("def f(a: {lt}, b: {rt}{arr}) -> int:\n    a {sym}= b\n    return 1\n")
        }
        OpSite::Binary(_) => {
            format!("def f(a: {lt}, b: {rt}{arr}) -> int:\n    k = a {sym} b\n    return 1\n")
        }
    }
}

/// Every row over {bool, int, float}: unary x 3, binary x 9, augmented (the arithmetic /
/// bitwise / `@` operators) x 9.
fn r4_rows() -> Vec<(OpSite, Opnd, Option<Opnd>, bool)> {
    let mut rows = Vec::new();
    for op in UNARY_OPS {
        for l in Opnd::NUMERIC {
            rows.push((OpSite::Unary(op), l, None, false));
        }
    }
    for op in BINARY_OPS {
        let augmentable = matches!(
            op,
            BinOp::Add
                | BinOp::Sub
                | BinOp::Mul
                | BinOp::Div
                | BinOp::FloorDiv
                | BinOp::Mod
                | BinOp::Pow
                | BinOp::MatMul
                | BinOp::BitAnd
                | BinOp::BitOr
                | BinOp::BitXor
                | BinOp::ShiftLeft
                | BinOp::ShiftRight
        );
        for l in Opnd::NUMERIC {
            for r in Opnd::NUMERIC {
                rows.push((OpSite::Binary(op), l, Some(r), false));
                if augmentable {
                    rows.push((OpSite::Binary(op), l, Some(r), true));
                }
            }
        }
    }
    rows
}

/// The agreement, as a list of disagreements (+ the probe counts).
fn r4_agreement() -> (Vec<String>, (usize, usize)) {
    let mut bad = Vec::new();
    let mut n = (0, 0);
    for (site, l, r, aug) in r4_rows() {
        for array_lane in [false, true] {
            let src = r4_probe(site, l, r, aug, array_lane);
            let Ok(module) = pyths_parser::parse(&src) else {
                continue; // `??` / `|>` spellings the parser does not take in this position
            };
            let analysis = forced_analysis(&module, "f");
            // EVERY emit-time refusal (an earlier, orthogonal refusal — the A2 bind — must not
            // mask which operator arm fired).
            crate::emit::EMIT_REFUSAL_LOG.with(|l| l.borrow_mut().clear());
            let (bytes, rej) = with_mutants(&[&OP_TABLE_ADMISSION_OFF], || {
                let mut e = WasmEmitter::new();
                let b = e.emit_module(&module, &analysis);
                (b, e.take_typed_rejections())
            });
            let log: Vec<String> = crate::emit::EMIT_REFUSAL_LOG.with(|l| {
                l.borrow()
                    .iter()
                    .filter(|(n, _)| n == "f")
                    .map(|(_, r)| r.clone())
                    .collect()
            });
            let op_arms: Vec<&String> = log.iter().filter(|r| r.contains("[515 op-")).collect();
            match op_cell(site, l, r) {
                Err(want) => {
                    n.1 += 1;
                    if op_arms.first().map(|r| r.as_str()) != Some(want.as_str()) {
                        bad.push(format!(
                            "NO-ROW {src:?}: operator arms {op_arms:?}, want {want:?}"
                        ));
                    }
                }
                Ok(_) => {
                    n.0 += 1;
                    // #493b Mb1a: the array-kernel lane takes the SAME lowering as the scalar lane
                    // (the frozen BASE aug exemptions are gone with the frozen arm).
                    if !op_arms.is_empty() {
                        bad.push(format!(
                            "ROW {src:?}: refused by an operator arm: {op_arms:?}"
                        ));
                    } else if rej.iter().all(|(n, _)| n != "f") {
                        if let Err(e) = wasmparser::Validator::new().validate_all(&bytes) {
                            bad.push(format!("ROW {src:?}: invalid module: {e}"));
                        }
                    }
                }
            }
        }
    }
    (bad, n)
}

/// THE agreement: admission bypassed (HIR via `forced_analysis`, the admission table off), every
/// row is force-emitted on the scalar and on the array-kernel lane. A row the table has NO lowering for
/// is refused with EXACTLY its reason (the emitter reads the same table); a row it has one for is
/// never refused by an operator arm and its module validates.
#[test]
fn spot_515_r4_op_table_agrees_with_the_emitter() {
    let (bad, n) = r4_agreement();
    println!(
        "op-table agreement: {} probes with a row, {} without",
        n.0, n.1
    );
    assert!(n.0 > 150 && n.1 > 100, "the enumeration shrank: {n:?}");
    assert!(bad.is_empty(), "{} disagreement(s): {bad:#?}", bad.len());
}

/// Paired control: the emitter gate off, every NO-ROW probe is refused by a PRIMITIVE arm with a
/// different reason — the agreement goes RED on exactly the no-row probes.
#[test]
fn nc_515_r4_agreement_goes_red_with_the_emit_gate_off() {
    let (bad, n) = with_mutants(&[&OP_TABLE_EMIT_OFF], r4_agreement);
    assert!(
        !bad.is_empty(),
        "OP_TABLE_EMIT_OFF must turn the agreement RED"
    );
    assert!(bad.iter().all(|b| b.starts_with("NO-ROW")), "{bad:#?}");
    assert!(bad.len() <= n.1);
}

// ─────────────── #515 r4 (B2): every argument is evaluated ONCE ───────────────

/// A helper that bumps element 0 (an effect) and returns a bool / int.
const BUMP_ARR: &str =
    "def g(a: Array[int64, 1], n: int) -> bool:\n    a[0] = a[0] + 1\n    return n > 0\n\n";
const BUMP_LIST: &str =
    "def g(xs: list[int], n: int) -> int:\n    xs[0] = xs[0] + 1\n    return n\n\n";

/// `abs` of an effectful call in a FROZEN kernel (the i32 fallback arm): CPython evaluates the
/// argument once — `a` = [10, 0, 0] ends [11, 0, 0] and `f` returns 1. Pre-r4 (the select
/// re-emitted the argument twice more): [13, 0, 0].
fn abs_eval_count() -> Out {
    let src =
        format!("{BUMP_ARR}def f(a: Array[int64, 1], n: int) -> int:\n    return abs(g(a, n))\n");
    run(&shipped(&src, "f"), "f", &[A::Arr(vec![10, 0, 0]), A::I(3)])
}

#[test]
fn spot_515_r4_abs_evaluates_its_argument_once() {
    assert_eq!(abs_eval_count(), Out::Ok(1, vec![A::Arr(vec![11, 0, 0])]));
}

#[test]
fn nc_515_r4_abs_triple_eval_goes_red() {
    assert_eq!(
        with_mutants(&[&ABS_TRIPLE_EVAL], abs_eval_count),
        Out::Ok(1, vec![A::Arr(vec![13, 0, 0])]),
        "ABS_TRIPLE_EVAL must restore the pre-r4 three evaluations"
    );
}

/// `min` / `max` (reached with HIR bypassed): the shipped driver over a forced analysis.
fn minmax(src: &str, args: &[A]) -> Out {
    let module = pyths_parser::parse(src).expect("parse");
    let out = crate::codegen_wasm_from(&module, forced_analysis(&module, "f"));
    assert!(
        out.compiled_functions.iter().any(|n| n == "f"),
        "{:?}\n{src}",
        out.rejected_functions
    );
    run(&out.wasm, "f", args)
}

#[test]
fn spot_515_r4_min_max_evaluate_each_argument_once() {
    for name in ["min", "max"] {
        let src = format!(
            "{BUMP_LIST}def f(xs: list[int], n: int) -> int:\n    return {name}(g(xs, n), g(xs, 5))\n"
        );
        // g runs once per argument (twice in all): xs[0] 10 -> 12. Pre-r4: four runs, 10 -> 14.
        let want = if name == "min" { 3 } else { 5 };
        assert_eq!(
            minmax(&src, &[l(&[10]), A::I(3)]),
            Out::Ok(want, vec![l(&[12])]),
            "{name}"
        );
    }
    // CPython: min(a, b) = b if b < a else a; max(a, b) = b if b > a else a.
    let f = |name: &str, x: f64, y: f64| {
        let src = format!("def f(x: float, y: float) -> float:\n    return {name}(x, y)\n");
        match minmax(&src, &[A::F(x), A::F(y)]) {
            Out::Ok(bits, _) => f64::from_bits(bits as u64),
            other => panic!("{other:?}"),
        }
    };
    assert_eq!(f("min", 1.0, f64::NAN), 1.0);
    assert!(f("min", f64::NAN, 1.0).is_nan());
    assert_eq!(f("max", 1.0, f64::NAN), 1.0);
    assert!(f("min", 0.0, -0.0).is_sign_positive());
    assert!(f("min", -0.0, 0.0).is_sign_negative());
    assert!(f("max", -0.0, 0.0).is_sign_negative());
    assert_eq!(f("max", 2.0, 3.5), 3.5);
    assert_eq!(f("min", 2.0, 3.5), 2.0);
}

// ─────────────── #515 r4: the drain invariant (a refusal names an eligible function) ───────────────

/// With the pre-r3 owner (`REFUSAL_OWNER_CUR_FUNC`: a lambda body's refusal names `<lambda N>`),
/// the shipped driver must FAIL CLOSED — nothing compiled, so no module holding the refusal's
/// `unreachable` ships. With the r3 owner, `f` alone is demoted and `h` stays admitted.
#[test]
fn spot_515_r4_drain_never_ships_a_stray_refusal() {
    let src = "def h(n: int) -> int:\n    return n + 1\n\ndef f(n: int) -> int:\n    g = lambda x: len(x)\n    return g(n)\n";
    let module = pyths_parser::parse(src).expect("parse");
    let drive = || {
        with_mutants(&[&STANDIN_TYPED_CHECK_OFF], || {
            crate::codegen_wasm_from(&module, forced_analysis(&module, "f"))
        })
    };
    let good = drive();
    assert!(
        !good.compiled_functions.iter().any(|n| n == "f"),
        "{:?}",
        good.compiled_functions
    );
    assert!(
        good.compiled_functions.iter().any(|n| n == "h"),
        "{:?}",
        good.rejected_functions
    );
    let stray = with_mutants(&[&REFUSAL_OWNER_CUR_FUNC], drive);
    assert!(
        stray.compiled_functions.is_empty(),
        "a refusal naming a non-eligible function must fail closed: {:?}",
        stray.compiled_functions
    );
    assert!(stray
        .rejected_functions
        .iter()
        .any(|(_, r)| r.contains("fails closed")));
}

/// A.4 A4-E (plans/PLAN_a4e.md E-3b): a `try` in a STRING kernel is admitted without the #445-interim continuation
/// guard because every str raise site goes through PLAN_445's primitive (`emit_raise_code` -> a `br` to the try's
/// dispatch). SPOT: the loop stops at the str `IndexError` and the handler sees the accumulation CPython sees
/// (`f(5)` = -3, `f(2)` = 2). PAIRED CONTROL: `RAISE_FALLTHROUGH_IN_TRY` (the legacy set-and-continue lowering the
/// interim guard models) is RED on the same witness -- the exemption is load-bearing on the primitive.
#[test]
fn a4e_str_kernel_try_stops_at_the_str_raise() {
    const S: &str = "@wasm\ndef f(n: int) -> int:\n    s = \"a\u{e9}\"\n    acc = 0\n    try:\n        for i in range(n):\n            t = s[i]\n            acc += len(t)\n        return acc\n    except IndexError:\n        return -acc - 1\n";
    let w = shipped(S, "f");
    assert_eq!(run(&w, "f", &[A::I(5)]), Out::Ok(-3, vec![]));
    assert_eq!(run(&w, "f", &[A::I(2)]), Out::Ok(2, vec![]));
    let red = with_mutants(&[&RAISE_FALLTHROUGH_IN_TRY], || shipped(S, "f"));
    assert_ne!(
        run(&red, "f", &[A::I(5)]),
        Out::Ok(-3, vec![]),
        "RAISE_FALLTHROUGH_IN_TRY RED"
    );
}

// ───────────── an exception raised in an `except` body needs its `__context__` ─────────────

/// CPython chains an exception raised while another is handled (`errors.c _PyErr_SetObject`): the
/// handled one becomes its `__context__`. The kernel error channel carries a class code only, so a
/// kernel whose `except` body can raise is not admitted (the function runs on the JS backend, which
/// chains). PAIRED: the same kernels with a body that cannot raise stay admitted (a division by a
/// non-zero constant, an integer power or shift that cannot raise), so the rule refuses the raising
/// bodies and nothing else.
#[test]
fn an_except_body_that_can_raise_keeps_the_function_off_wasm() {
    let kernel = |handler: &str| {
        format!(
            "import math\ndef f(n: int) -> int:\n    acc = 0\n    try:\n        if n > 1:\n            raise ValueError\n        acc = n\n    except ValueError:\n{handler}    return acc\n"
        )
    };
    for raising in [
        "        raise KeyError\n",
        "        raise KeyError(\"k\")\n",
        "        assert n < 0\n",
        "        acc = n // (n - n)\n",
        "        acc = n % acc\n",
        "        acc = acc ** -1\n",
        "        acc = n << acc - 1\n",
        "        acc = int(math.sqrt(n - 5))\n",
        "        if n > 5:\n            raise KeyError\n",
        "        while acc < 3:\n            acc += 1\n            assert acc < 2\n",
    ] {
        assert!(
            admitted(&kernel(raising)).is_empty(),
            "an except body that can raise was admitted:\n{raising}"
        );
    }
    // reading the handled-exception state, re-raising it or setting a cause: never a kernel
    for reader in [
        "import sys\ndef f(n: int) -> int:\n    if sys.exception() is None:\n        return n\n    return -n\n",
        "import sys\ndef f(n: int) -> int:\n    return len(sys.exc_info()) + n\n",
        "def f(n: int) -> int:\n    try:\n        raise ValueError\n    except ValueError:\n        raise\n",
        "def f(n: int) -> int:\n    raise ValueError from KeyError\n",
    ] {
        assert!(
            admitted(reader).is_empty(),
            "a kernel that reads the handled-exception state was admitted:\n{reader}"
        );
    }
    for quiet in [
        "        acc = -1\n",
        "        return -acc - 1\n",
        "        acc = n * 2 + 1\n",
        "        acc = abs(n)\n",
        "        acc = n // 1\n",
        "        acc = n ** 2\n",
        "        acc = n << 1\n",
        "        if n > 5:\n            acc = 5\n        else:\n            acc = n - 1\n",
        "        while acc < 3:\n            acc += 1\n",
        "        pass\n",
    ] {
        assert_eq!(
            admitted(&kernel(quiet)),
            vec!["f".to_string()],
            "an except body that cannot raise was refused:\n{quiet}"
        );
    }
}

// ───────────── #611: the nested 2-D subscript `a[i][j]` raises at `a[i]` before `j` runs ─────────────

use crate::emit::NESTED_2D_EAGER_AXES;

const BUMP2_611: &str = "def bump2(out: Array[int64, 1]) -> int:\n    out[0] = 7\n    return 0\n\n";

/// CPython 3.14 (traced): `a[5][j]` / `a[5][j] = v` / `a[5][j] += v` raise IndexError at `a[5]`
/// BEFORE `j` is evaluated (so `bump2`'s store never happens: out = [0]); the tuple form
/// `a[5, j]` builds `(5, j)` first (out = [7]). Each SPOT is paired with `NESTED_2D_EAGER_AXES`
/// (the pre-#611 lowering: both axes, then one combined check), which must turn exactly the
/// nested rows RED (out = [7]) and leave the tuple / in-bounds keeps unchanged.
#[test]
fn spot_611_nested_2d_first_axis_raises_before_the_second_runs() {
    // #565: an array subscript's out-of-range raise is the `array_index` entry (NumPy's value-dependent text)
    let ie = gen(pyths_hir::GenRaise::ArrayIndex);
    let a11 = || A::Arr2(1, vec![11]);
    let out = |v: i64| A::Arr(vec![v]);
    // (tag, kernel body of `f(a, out)`, fixed outcome, mutant outcome)
    let cases: Vec<(&str, &str, Out, Out)> = vec![
        (
            "load",
            "    return a[5][bump2(out)]\n",
            Out::Err(ie, vec![a11(), out(0)]),
            Out::Err(ie, vec![a11(), out(7)]),
        ),
        (
            "store",
            "    a[5][bump2(out)] = 3\n    return 0\n",
            Out::Err(ie, vec![a11(), out(0)]),
            Out::Err(ie, vec![a11(), out(7)]),
        ),
        (
            "aug",
            "    a[5][bump2(out)] += 3\n    return 0\n",
            Out::Err(ie, vec![a11(), out(0)]),
            Out::Err(ie, vec![a11(), out(7)]),
        ),
        (
            "try",
            "    try:\n        x = a[5][bump2(out)]\n    except IndexError:\n        return -1\n    return x\n",
            Out::Ok(-1, vec![a11(), out(0)]),
            Out::Ok(-1, vec![a11(), out(7)]),
        ),
        // keeps: the tuple form evaluates both axes first; an in-bounds nested access runs `j`
        (
            "tuple_keep",
            "    return a[5, bump2(out)]\n",
            Out::Err(ie, vec![a11(), out(7)]),
            Out::Err(ie, vec![a11(), out(7)]),
        ),
        (
            "inbounds_keep",
            "    return a[0][bump2(out)]\n",
            Out::Ok(11, vec![a11(), out(7)]),
            Out::Ok(11, vec![a11(), out(7)]),
        ),
        (
            "aug_inbounds_keep",
            "    a[0][bump2(out)] += 3\n    return a[0][0]\n",
            Out::Ok(14, vec![A::Arr2(1, vec![14]), out(7)]),
            Out::Ok(14, vec![A::Arr2(1, vec![14]), out(7)]),
        ),
    ];
    for (tag, body, fixed, red) in cases {
        let src =
            format!("{BUMP2_611}def f(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n{body}");
        let args = [a11(), out(0)];
        // the `try` row is refused by the #445-interim admission guard; its root-fixed lowering
        // (`br` to the handler's dispatch) is emitted with HIR bypassed, as the #445 SPOTs do
        let build = || {
            if tag == "try" {
                force_emit(&src, "f")
            } else {
                shipped(&src, "f")
            }
        };
        assert_eq!(run(&build(), "f", &args), fixed, "#611 {tag}");
        let mutant = with_mutants(&[&NESTED_2D_EAGER_AXES], build);
        assert_eq!(
            run(&mutant, "f", &args),
            red,
            "NESTED_2D_EAGER_AXES must restore the pre-#611 order: {tag}"
        );
    }
}

/// #565 round 2 (sweep5b B1): the sink check's paired controls (moved here from `err_ledger.rs` so that the
/// checker itself names no encoder; this `cfg(test)` controls file is in `tools/prod_exec/regions.py` EXCLUDED).
///
/// The paired controls of the sink check, on the EMITTED bytes and ledger of a real module: the shipped module is
/// GREEN, and each plant (the round-1 witness 6-for-39 in a mixed user/generated module, a dropped table row, an
/// off-table write, a raw write without provenance, a non-constant producer, a user provenance with no statement, a
/// reused user site, an `assert` claiming another code, a splice that adds a write) is RED.
mod err_ledger {
    use crate::err_ledger::*;
    use pyths_hir::GenRaise;
    use pyths_syntax::ast::Module;
    use pyths_syntax::span::Span;
    use wasmparser::{Parser, Payload};

    const MIXED: &str = "def f(a: int, b: int) -> int:\n    return a << b\n\n\n\
        def g(x: int) -> int:\n    assert x > 0\n    return x\n\n\n\
        def h(x: int) -> int:\n    if x > 5:\n        raise ValueError(\"big\")\n    return 10 // x\n\n\n\
        def k(x: int) -> int:\n    if x > 5:\n        raise ValueError\n    return x\n";

    fn emit(src: &str) -> (Vec<u8>, Vec<Entry>, Module) {
        let module = pyths_parser::parse(src).expect("parse");
        let out = crate::codegen_wasm(&module);
        let mut analysis = pyths_hir::analyze_module(&module);
        analysis
            .eligible
            .retain(|n, _| out.compiled_functions.contains(n));
        let mut e = crate::emit::WasmEmitter::new();
        let bytes = e.emit_module(&module, &analysis);
        let ledger = e.ledger_for_test();
        (bytes, ledger, module)
    }

    /// `bytes` with the `n`-th `i32.const <from>; global.set __err_code` rewritten to `<to>` (same width).
    fn patch_write(bytes: &[u8], from: i32, to: i32) -> Vec<u8> {
        assert!(
            (0..64).contains(&from) && (0..64).contains(&to),
            "one-byte sleb only"
        );
        let g = {
            let mut g = None;
            for p in Parser::new(0).parse_all(bytes) {
                if let Ok(Payload::ExportSection(r)) = p {
                    for ex in r.into_iter().flatten() {
                        if ex.name == "__err_code" {
                            g = Some(ex.index);
                        }
                    }
                }
            }
            g.expect("the module exports __err_code")
        };
        assert!(g < 128);
        let pat = [0x41u8, from as u8, 0x24, g as u8];
        let at = bytes
            .windows(4)
            .position(|w| w == pat)
            .expect("the write is in the bytes");
        let mut out = bytes.to_vec();
        out[at + 1] = to as u8;
        out
    }

    #[test]
    fn shipped_mixed_module_is_green() {
        let (bytes, ledger, module) = emit(MIXED);
        assert!(ledger
            .iter()
            .any(|e| e.prov == RaiseProv::Generated(GenRaise::NegativeShift)));
        assert!(ledger
            .iter()
            .any(|e| matches!(e.prov, RaiseProv::Assert(_))));
        assert!(ledger.iter().any(|e| matches!(e.prov, RaiseProv::User(_))));
        assert_eq!(check(&bytes, &ledger, &module), Ok(()));
    }

    #[test]
    fn six_for_thirty_nine_in_a_mixed_module_is_red() {
        // the round-1 witness: the negative-shift site writes the class code 6, and the module has an `assert`
        // (round 1's module-wide rule authorized 6 for every site) -- in the bytes alone, and in bytes + ledger
        let (bytes, ledger, module) = emit(MIXED);
        let planted = patch_write(&bytes, 39, 6);
        let e = check(&planted, &ledger, &module).unwrap_err();
        assert!(
            e.contains("is code 6 but its ledger entry is code 39"),
            "{e}"
        );
        let mut l2 = ledger.clone();
        for x in &mut l2 {
            if x.prov == RaiseProv::Generated(GenRaise::NegativeShift) {
                x.code = 6;
            }
        }
        let e = check(&planted, &l2, &module).unwrap_err();
        assert!(
            e.contains("`negative_shift` writes code 6; the generated-raise table's row is 39"),
            "{e}"
        );
    }

    #[test]
    fn ledger_entry_without_a_write_is_red() {
        // the emitted bytes lost a raise the primitive recorded: the leftover entry is refused, not ignored
        let (bytes, mut ledger, module) = emit(MIXED);
        let extra = ledger[0].clone();
        ledger.push(extra);
        let e = check(&bytes, &ledger, &module).unwrap_err();
        assert!(e.contains("has no such write left"), "{e}");
    }

    #[test]
    fn dropped_table_row_is_red() {
        let (bytes, ledger, module) = emit(MIXED);
        let mut gen = table();
        assert_eq!(check_with(&bytes, &ledger, &module, &gen), Ok(()));
        gen.remove("negative_shift");
        let e = check_with(&bytes, &ledger, &module, &gen).unwrap_err();
        assert!(e.contains("has no such row"), "{e}");
    }

    #[test]
    fn off_table_write_is_red() {
        let (bytes, mut ledger, module) = emit(MIXED);
        let planted = patch_write(&bytes, 39, 63 /* ArrayIndex's row, not this site's */);
        for x in &mut ledger {
            if x.prov == RaiseProv::Generated(GenRaise::NegativeShift) {
                x.code = 63;
            }
        }
        let e = check(&planted, &ledger, &module).unwrap_err();
        assert!(e.contains("the generated-raise table's row is 39"), "{e}");
    }

    #[test]
    fn raw_write_without_provenance_is_red() {
        let (bytes, ledger, module) = emit(MIXED);
        // the ledger loses the first entry: its write has no provenance
        let e = check(&bytes, &ledger[1..], &module).unwrap_err();
        assert!(
            e.contains("is code") || e.contains("no ledger entry"),
            "{e}"
        );
        // a ledger entry with no write left
        let mut l2 = ledger.clone();
        l2.push(ledger[0].clone());
        let e = check(&bytes, &l2, &module).unwrap_err();
        assert!(e.contains("has no such write left"), "{e}");
    }

    #[test]
    fn non_constant_producer_is_red() {
        use wasm_encoder::{
            CodeSection, ConstExpr, ExportKind, ExportSection, Function, FunctionSection,
            GlobalSection, GlobalType, Instruction, Module as M, TypeSection, ValType,
        };
        let mut m = M::new();
        let mut ty = TypeSection::new();
        ty.ty().function(vec![ValType::I32], vec![]);
        m.section(&ty);
        let mut fs = FunctionSection::new();
        fs.function(0);
        m.section(&fs);
        let mut gs = GlobalSection::new();
        gs.global(
            GlobalType {
                val_type: ValType::I32,
                mutable: true,
                shared: false,
            },
            &ConstExpr::i32_const(0),
        );
        m.section(&gs);
        let mut ex = ExportSection::new();
        ex.export("__err_code", ExportKind::Global, 0);
        m.section(&ex);
        let mut code = CodeSection::new();
        let mut f = Function::new(vec![]);
        // a constant EARLIER in the body must not stand in for the write's own producer
        f.instruction(&Instruction::I32Const(39));
        f.instruction(&Instruction::Drop);
        f.instruction(&Instruction::LocalGet(0));
        f.instruction(&Instruction::GlobalSet(0));
        f.instruction(&Instruction::End);
        code.function(&f);
        m.section(&code);
        let module = pyths_parser::parse("def z() -> int:\n    return 0\n").unwrap();
        let e = check(&m.finish(), &[], &module).unwrap_err();
        assert!(e.contains("not an `i32.const`"), "{e}");
    }

    #[test]
    fn user_provenance_without_statement_is_red() {
        let (bytes, mut ledger, module) = emit(MIXED);
        for x in &mut ledger {
            if let RaiseProv::User(s) = x.prov {
                x.prov = RaiseProv::User(Span {
                    start: s.start + 1,
                    end: s.end,
                });
                break;
            }
        }
        let e = check(&bytes, &ledger, &module).unwrap_err();
        assert!(e.contains("no (unused) `raise` statement"), "{e}");
    }

    #[test]
    fn user_provenance_in_an_engine_helper_is_red() {
        // an engine helper's `raise TypeError()` mapped back to its class code (the `rs-engine-*-unmapped` mutants):
        // its statement IS in the module, so only the helper rule refuses it
        let (bytes, mut ledger, module) = emit(MIXED);
        let helper = crate::engine::engine_name(crate::engine::NameClass::Helper, "probe");
        assert!(crate::engine::is_engine_helper(&helper));
        let x = ledger
            .iter_mut()
            .find(|x| matches!(x.prov, RaiseProv::User(_)))
            .expect("the mixed module has a user raise");
        x.func = helper;
        let e = check(&bytes, &ledger, &module).unwrap_err();
        assert!(e.contains("is an engine helper"), "{e}");
    }

    #[test]
    fn reused_user_site_is_red() {
        // `h` and `k` both raise ValueError; `k`'s write claims `h`'s raise site
        let (bytes, mut ledger, module) = emit(MIXED);
        let users: Vec<usize> = (0..ledger.len())
            .filter(|&i| matches!(ledger[i].prov, RaiseProv::User(_)))
            .collect();
        assert_eq!(users.len(), 2, "{ledger:?}");
        ledger[users[1]].prov = ledger[users[0]].prov;
        let e = check(&bytes, &ledger, &module).unwrap_err();
        assert!(e.contains("no (unused) `raise` statement"), "{e}");
    }

    #[test]
    fn assert_claiming_another_code_is_red() {
        let (bytes, ledger, module) = emit(MIXED);
        let i = ledger
            .iter()
            .position(|e| matches!(e.prov, RaiseProv::Assert(_)))
            .unwrap();
        let planted = patch_write(&bytes, 6, 2);
        let mut l2 = ledger.clone();
        l2[i].code = 2;
        let e = check(&planted, &l2, &module).unwrap_err();
        assert!(e.contains("not AssertionError's"), "{e}");
    }

    #[test]
    fn splice_that_adds_or_changes_a_write_is_red() {
        let (bytes, _ledger, _module) = emit(MIXED);
        assert_eq!(same_writes(&bytes, &bytes), Ok(()));
        let changed = patch_write(&bytes, 39, 6);
        assert!(same_writes(&bytes, &changed)
            .unwrap_err()
            .contains("differ"));
        // the shipped splice keeps them: the codegen output vs the published module
        let fin = crate::crm::finalize(&bytes).expect("splice");
        assert_eq!(same_writes(&bytes, &fin), Ok(()));
    }
}
