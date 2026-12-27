//! Implicit-None exits on the scalar WASM path (`pyths_hir::check_implicit_none_exit`).
//!
//! CPython returns None from every exit that is not `return <value>`. The WASM scalar ABI has no
//! None, and the emitter closes every typed body with a zero sentinel, so an admitted `-> int`
//! function that fell off its end returned 0 (0.0, False) where CPython returns None. The ONE
//! decision (HIR admission) refuses every such function. The function then stays on the CPython
//! (pip `@wasm`) or JS (auto-routing) path.
//!
//! * SPOTs: every implicit-None shape is REFUSED, with a reason naming the path.
//! * PRECISION: every always-returning shape stays ADMITTED and equals CPython (the refusal is
//!   conditional, not a blanket one).
//! * FALSE WORLD (paired negative control): with the refusal off
//!   (`AdmissionFaults { implicit_none_exit_off: true }`, the `implicit_none_zero_default`
//!   mutant), the same functions are admitted and return the zero sentinel. So the refusal is
//!   load-bearing.
//!
//! The shipped-path twin (the real `pyths`, the pip `@wasm` decorator, `py -3.14` as the oracle,
//! the JS lane and `pyths run`) is `tests/pythscribe/test_wasm_implicit_none.py`.

use pyths_codegen_wasm::codegen_wasm;
use pyths_codegen_wasm::emit::WasmEmitter;
use pyths_hir::{analyze_module_with_faults, AdmissionFaults};

#[derive(Clone, Copy, Debug, PartialEq)]
enum V {
    I(i64),
    F(f64),
    B(i32),
}

impl V {
    fn to_wasmi(self) -> wasmi::Val {
        match self {
            V::I(v) => wasmi::Val::I64(v),
            V::F(v) => wasmi::Val::F64(v.into()),
            V::B(v) => wasmi::Val::I32(v),
        }
    }
}

fn instance(wasm: &[u8]) -> (wasmi::Store<()>, wasmi::Instance) {
    wasmparser::validate(wasm).expect("emitted module must validate");
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, wasm).expect("load");
    let mut store = wasmi::Store::new(&engine, ());
    let linker = <wasmi::Linker<()>>::new(&engine);
    let inst = linker
        .instantiate(&mut store, &module)
        .expect("instantiate")
        .start(&mut store)
        .expect("start");
    (store, inst)
}

fn run(wasm: &[u8], fname: &str, args: &[V], want: V) -> V {
    let (mut store, inst) = instance(wasm);
    let f = inst.get_func(&store, fname).expect("export");
    let params: Vec<wasmi::Val> = args.iter().map(|a| a.to_wasmi()).collect();
    let mut out = [want.to_wasmi()];
    f.call(&mut store, &params, &mut out).expect("call");
    match out[0] {
        wasmi::Val::I64(v) => V::I(v),
        wasmi::Val::F64(v) => V::F(f64::from(v)),
        wasmi::Val::I32(v) => V::B(v),
        ref other => panic!("unexpected return {other:?}"),
    }
}

/// (source, function, a None-returning argument list, the reason fragment).
/// Every shape returns None in CPython on these arguments.
const NONE_SHAPES: &[(&str, &str, &[V], &str)] = &[
    (
        "def f(x: int) -> int:\n    if x > 0:\n        return 1\n",
        "f",
        &[V::I(-1)],
        "an `if` that can complete",
    ),
    (
        "def f(x: float) -> float:\n    if x > 0.0:\n        return 1.5\n",
        "f",
        &[V::F(-1.0)],
        "an `if` that can complete",
    ),
    (
        "def f(x: int) -> bool:\n    if x > 0:\n        return True\n",
        "f",
        &[V::I(-1)],
        "an `if` that can complete",
    ),
    (
        "def f(x: int) -> int:\n    if x > 0:\n        return 1\n    elif x < -5:\n        return 2\n",
        "f",
        &[V::I(-1)],
        "an `if` that can complete",
    ),
    (
        "def f(x: int) -> int:\n    y = x * 2\n",
        "f",
        &[V::I(3)],
        "no `return` on that path",
    ),
    (
        "def f(x: int) -> int:\n    i = 0\n    while i < x:\n        if i == 5:\n            return i\n        i += 1\n",
        "f",
        &[V::I(2)],
        "a `while` loop that can exit normally",
    ),
    (
        "def f(x: int) -> int:\n    while True:\n        x += 1\n        if x > 10:\n            break\n",
        "f",
        &[V::I(1)],
        "a `while` loop that can exit normally",
    ),
    (
        "def f(x: int) -> int:\n    for i in range(x):\n        if i == 7:\n            return i\n",
        "f",
        &[V::I(3)],
        "a `for` loop that can exit normally",
    ),
    (
        "def f(x: int) -> int:\n    for i in range(x):\n        if i == 7:\n            return i\n    else:\n        x = 0\n",
        "f",
        &[V::I(3)],
        "a `for` loop that can exit normally",
    ),
    (
        "def f(x: int) -> int:\n    try:\n        if x < 0:\n            raise ValueError\n        return x\n    except ValueError:\n        pass\n",
        "f",
        &[V::I(-1)],
        "a `try` whose body or handler",
    ),
    (
        "def f(x: int) -> int:\n    if x > 0:\n        return 2\n    return\n",
        "f",
        &[V::I(-1)],
        "a bare `return`",
    ),
    (
        "def f(x: int) -> float:\n    for i in range(x):\n        if i > 2:\n            return\n    return 1.0\n",
        "f",
        &[V::I(5)],
        "a bare `return`",
    ),
];

#[test]
fn spot_every_implicit_none_shape_is_refused_with_the_path() {
    for (src, fname, _, why) in NONE_SHAPES {
        let module = pyths_parser::parse(src).expect("parse");
        let out = codegen_wasm(&module);
        assert!(
            !out.compiled_functions.iter().any(|n| n == fname),
            "`{fname}` can return None and must be REFUSED from WASM:\n{src}"
        );
        let reason = out
            .rejected_functions
            .iter()
            .find(|(n, _)| n == fname)
            .map(|(_, r)| r.clone())
            .unwrap_or_default();
        assert!(
            reason.contains("can return None") && reason.contains(why),
            "`{fname}` refused for the wrong reason (want `{why}`): {reason}\n{src}"
        );
        assert!(
            reason.contains("has no None"),
            "the reason must name the annotation that has no None: {reason}"
        );
    }
}

/// `return None` in a scalar function and the shapes WASM does not admit at all (try/finally,
/// match) stay refused: CPython's None is never replaced by a zero.
#[test]
fn spot_other_none_paths_stay_refused() {
    for src in [
        "def f(x: int) -> int:\n    if x > 0:\n        return 2\n    return None\n",
        "def f(x: int) -> int:\n    try:\n        return x\n    finally:\n        x = 0\n",
        "def f(x: int) -> int:\n    try:\n        return x\n    finally:\n        return None\n",
        "def f(x: int) -> int:\n    match x:\n        case 1:\n            return 1\n",
        "def f(x: int) -> int:\n    yield x\n",
    ] {
        let module = pyths_parser::parse(src).expect("parse");
        let out = codegen_wasm(&module);
        assert!(
            !out.compiled_functions.iter().any(|n| n == "f"),
            "must stay refused:\n{src}"
        );
    }
}

/// The authority alone, on the shapes the WASM body checker refuses before it (so the end-to-end
/// test above cannot see them): `match` without an irrefutable case, `try/finally`, `return None`.
#[test]
fn authority_classifies_unadmitted_shapes() {
    let decide = |src: &str| {
        let module = pyths_parser::parse(src).expect("parse");
        match &module.body[0].kind {
            pyths_syntax::ast::StmtKind::FuncDef {
                body, return_type, ..
            } => {
                let rt = return_type
                    .as_ref()
                    .map(pyths_types::types::resolve_type)
                    .unwrap_or(pyths_types::types::Type::Void);
                pyths_hir::check_implicit_none_exit(&rt, body)
            }
            _ => unreachable!(),
        }
    };
    let none = [
        "def f(x: int) -> int:\n    match x:\n        case 1:\n            return 1\n",
        "def f(x: int) -> int:\n    match x:\n        case 1:\n            return 1\n        case _ if x > 3:\n            return 2\n",
        "def f(x: int) -> int:\n    match x:\n        case 1:\n            return 1\n        case _:\n            pass\n",
        "def f(x: int) -> int:\n    return None\n",
        "def f(x: int) -> int:\n    try:\n        return x\n    finally:\n        return None\n",
        "def f(x: int) -> int:\n    try:\n        x = 1\n    finally:\n        x = 2\n",
        "def f(x: int) -> int:\n    with open('a') as h:\n        return 1\n",
    ];
    for src in none {
        assert!(
            decide(src).is_err(),
            "must be classified None-reachable:\n{src}"
        );
    }
    let value = [
        "def f(x: int) -> int:\n    match x:\n        case 1:\n            return 1\n        case _:\n            return 2\n",
        "def f(x: int) -> int:\n    match x:\n        case 1:\n            return 1\n        case y:\n            return y\n",
        "def f(x: int) -> int:\n    try:\n        x = 1\n    finally:\n        return 3\n",
        "def f(x: int) -> int:\n    try:\n        x = 1\n    except ValueError:\n        return 2\n    else:\n        return 3\n",
        "def f(x: int) -> None:\n    if x:\n        return\n",
        "def f(x: int):\n    pass\n",
    ];
    for src in value {
        assert!(
            decide(src).is_ok(),
            "must be classified always-value:\n{src}: {:?}",
            decide(src)
        );
    }
}

/// (source, function, args, the CPython value): every reachable exit is `return <value>` or
/// `raise`, so these stay admitted and exact.
const VALUE_SHAPES: &[(&str, &str, &[V], V)] = &[
    (
        "def f(x: int) -> int:\n    if x > 0:\n        return 1\n    else:\n        return 2\n",
        "f",
        &[V::I(-1)],
        V::I(2),
    ),
    (
        "def f(x: int) -> int:\n    if x > 0:\n        return 1\n    return 2\n",
        "f",
        &[V::I(-1)],
        V::I(2),
    ),
    (
        "def f(x: int) -> int:\n    if x > 0:\n        return 1\n    elif x < -5:\n        return 2\n    else:\n        return 3\n",
        "f",
        &[V::I(-1)],
        V::I(3),
    ),
    (
        "def f(x: int) -> int:\n    while True:\n        if x > 3:\n            return x\n        x += 1\n",
        "f",
        &[V::I(1)],
        V::I(4),
    ),
    (
        "def f(x: int) -> int:\n    while 1:\n        x += 2\n        if x > 9:\n            return x\n",
        "f",
        &[V::I(1)],
        V::I(11),
    ),
    (
        "def f(x: int) -> int:\n    s = 0\n    for i in range(x):\n        s += i\n    return s\n",
        "f",
        &[V::I(5)],
        V::I(10),
    ),
    (
        "def f(x: int) -> int:\n    for i in range(x):\n        if i == 2:\n            return i\n    else:\n        return -1\n",
        "f",
        &[V::I(1)],
        V::I(-1),
    ),
    (
        "def f(x: int) -> int:\n    try:\n        if x < 0:\n            raise ValueError\n        return x\n    except ValueError:\n        return -7\n",
        "f",
        &[V::I(-1)],
        V::I(-7),
    ),
    (
        "def f(x: int) -> int:\n    if x < 0:\n        raise ValueError\n    return x\n",
        "f",
        &[V::I(4)],
        V::I(4),
    ),
    (
        "def f(x: float) -> float:\n    if x > 0.0:\n        return x\n    return -x\n",
        "f",
        &[V::F(-2.5)],
        V::F(2.5),
    ),
    (
        "def f(x: int) -> bool:\n    if x > 0:\n        return True\n    return False\n",
        "f",
        &[V::I(-1)],
        V::B(0),
    ),
    (
        "def f(x: int) -> int:\n    return x\n    return\n",
        "f",
        &[V::I(6)],
        V::I(6),
    ),
];

#[test]
fn precision_always_returning_shapes_stay_admitted_and_exact() {
    for (src, fname, args, want) in VALUE_SHAPES {
        let module = pyths_parser::parse(src).expect("parse");
        let out = codegen_wasm(&module);
        assert!(
            out.compiled_functions.iter().any(|n| n == fname),
            "`{fname}` always returns a value and must stay WASM-ADMITTED; rejected={:?}\n{src}",
            out.rejected_functions
        );
        let got = run(&out.wasm, fname, args, *want);
        match (got, *want) {
            (V::F(g), V::F(w)) => assert_eq!(g.to_bits(), w.to_bits(), "{src}"),
            _ => assert_eq!(got, *want, "{src}"),
        }
    }
}

/// A void / `-> None` function's implicit None IS its value: never refused for it.
#[test]
fn precision_void_functions_unaffected() {
    for src in [
        "def f(x: int) -> None:\n    if x > 0:\n        return\n",
        "def f(x: int):\n    y = x\n",
    ] {
        let module = pyths_parser::parse(src).expect("parse");
        let out = codegen_wasm(&module);
        assert!(
            !out.rejected_functions
                .iter()
                .any(|(_, r)| r.contains("can return None")),
            "a void function must not get the implicit-None refusal: {:?}\n{src}",
            out.rejected_functions
        );
    }
}

/// FALSE WORLD (the paired negative control): with the refusal off, every implicit-None shape
/// the WASM body checker admits is emitted and returns the ZERO sentinel where CPython returns
/// None.
#[test]
fn false_world_refusal_off_returns_the_zero_sentinel() {
    let off = AdmissionFaults {
        implicit_none_exit_off: true,
        ..AdmissionFaults::default()
    };
    let mut reached = 0;
    for (src, fname, args, _) in NONE_SHAPES {
        let module = pyths_parser::parse(src).expect("parse");
        let analysis = analyze_module_with_faults(&module, off);
        if !analysis.eligible.contains_key(*fname) {
            continue; // refused for another reason (e.g. the bare `return`'s invalid lowering)
        }
        let wasm = WasmEmitter::new().emit_module(&module, &analysis);
        if wasmparser::validate(&wasm).is_err() {
            continue; // the bare-`return` shapes fail validation in the false world
        }
        let zero = match args[0] {
            V::F(_) => V::F(0.0),
            _ if src.contains("-> bool") => V::B(0),
            _ if src.contains("-> float") => V::F(0.0),
            _ => V::I(0),
        };
        let got = run(&wasm, fname, args, zero);
        assert_eq!(
            got, zero,
            "the unguarded lowering returns the zero sentinel (CPython: None):\n{src}"
        );
        reached += 1;
    }
    assert!(
        reached >= 9,
        "the false world must reach the fall-off shapes (reached {reached})"
    );
    // The default analysis (the shipped one) refuses the very same functions.
    for (src, fname, _, _) in NONE_SHAPES {
        let module = pyths_parser::parse(src).expect("parse");
        let analysis = analyze_module_with_faults(&module, AdmissionFaults::default());
        assert!(!analysis.eligible.contains_key(*fname), "{src}");
    }
}
