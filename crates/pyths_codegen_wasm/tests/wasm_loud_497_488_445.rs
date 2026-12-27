//! v0.2.10 loud-correctness fold — #497 (walker class), #488 (container
//! augassign), #445-interim (the err_code continuation class).
//!
//! Every SPOT runs the EMITTED module under `wasmi` and compares against the
//! CPython value (spelled out; the shipped-path twin of each SPOT — compile with
//! the real `pyths` binary, run under wasmtime, diff against a live CPython —
//! is `tests/pythscribe/test_wasm_loud_497_488_445.py`).
//!
//! Paired negative controls (anti-vacuity):
//!   * #497 — `collect_math_imports` must see a `math.X`/`**` in EVERY position
//!     (`collector_sees_every_position_497`); the traversal is the exhaustive
//!     `pyths_syntax::walk`, whose own unit tests fail if a same-scope body
//!     (e.g. the `try` body) is dropped. The recorded mutation drill (Try arm
//!     emptied → these SPOTs panic) is in `review/…-negative-controls-*.md`.
//!   * #488 — a FALSE WORLD: the refused function is forced back into
//!     the eligible set and emitted anyway (`force_emit`); its result DIVERGES
//!     from CPython. So the refusal is load-bearing, not vacuous.
//!   * #445 — since the #515/#445 root fix (PLAN_445 §2) the force-emitted
//!     witnesses EQUAL CPython; their paired RED mutants are in-crate
//!     (`err_propagation_controls`), and the interim refusal is kept (not widened).
//!   * precision — sound shapes stay ADMITTED (the refusals are conditional).

use std::collections::{BTreeSet, HashMap};

use pyths_codegen_wasm::codegen_wasm;
use pyths_codegen_wasm::emit::{collect_math_imports, WasmEmitter};
use pyths_hir::{analyze_module, WasmFuncInfo};
use pyths_syntax::ast::StmtKind;
use pyths_types::types::{resolve_type, Type};

// ───────────────────────────────── helpers ─────────────────────────────────

#[derive(Clone, Copy, Debug, PartialEq)]
enum V {
    I(i64),
    F(f64),
}

impl V {
    fn to_wasmi(self) -> wasmi::Val {
        match self {
            V::I(v) => wasmi::Val::I64(v),
            V::F(v) => wasmi::Val::F64(v.into()),
        }
    }
}

fn admitted(src: &str) -> (Vec<u8>, Vec<String>, Vec<(String, String)>) {
    let module = pyths_parser::parse(src).expect("parse");
    let out = codegen_wasm(&module);
    // #534: the module a host instantiates is the FINAL (spliced) one
    let wasm = if out.wasm.is_empty() {
        out.wasm
    } else {
        pyths_codegen_wasm::crm::finalize(&out.wasm).expect("splice")
    };
    (wasm, out.compiled_functions, out.rejected_functions)
}

type Unary = fn(f64) -> f64;
type Binary = fn(f64, f64) -> f64;

fn instance(wasm: &[u8]) -> (wasmi::Store<()>, wasmi::Instance) {
    wasmparser::validate(wasm).expect("emitted module must validate");
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, wasm).expect("load");
    let mut store = wasmi::Store::new(&engine, ());
    let mut linker = <wasmi::Linker<()>>::new(&engine);
    let unary: [(&str, Unary); 15] = [
        ("sqrt", f64::sqrt),
        ("sin", f64::sin),
        ("cos", f64::cos),
        ("tan", f64::tan),
        ("asin", f64::asin),
        ("acos", f64::acos),
        ("atan", f64::atan),
        ("log", f64::ln),
        ("log2", f64::log2),
        ("log10", f64::log10),
        ("exp", f64::exp),
        ("ceil", f64::ceil),
        ("floor", f64::floor),
        ("fabs", f64::abs),
        ("trunc", f64::trunc),
    ];
    for (name, f) in unary {
        let h = wasmi::Func::wrap(&mut store, move |x: f64| -> f64 { f(x) });
        let _ = linker.define("math", name, h);
    }
    let binary: [(&str, Binary); 2] = [("atan2", f64::atan2), ("pow", f64::powf)];
    for (name, f) in binary {
        let h = wasmi::Func::wrap(&mut store, move |a: f64, b: f64| -> f64 { f(a, b) });
        let _ = linker.define("math", name, h);
    }
    let inst = linker
        .instantiate(&mut store, &module)
        .expect("instantiate")
        .start(&mut store)
        .expect("start");
    (store, inst)
}

/// Call `fname(args)` and return (value, __err_code) — err_code 0 when the
/// module has no error channel.
fn run(wasm: &[u8], fname: &str, args: &[V], ret_float: bool) -> (V, i32) {
    let (mut store, inst) = instance(wasm);
    let f = inst.get_func(&store, fname).expect("export");
    let params: Vec<wasmi::Val> = args.iter().map(|a| a.to_wasmi()).collect();
    let mut out = [if ret_float {
        wasmi::Val::F64(0.0f64.into())
    } else {
        wasmi::Val::I64(0)
    }];
    f.call(&mut store, &params, &mut out).expect("call");
    let err = inst
        .get_global(&store, "__err_code")
        .map(|g| match g.get(&store) {
            wasmi::Val::I32(v) => v,
            _ => panic!("__err_code not i32"),
        })
        .unwrap_or(0);
    let v = match out[0] {
        wasmi::Val::I64(v) => V::I(v),
        wasmi::Val::F64(v) => V::F(f64::from(v)),
        ref other => panic!("unexpected return {other:?}"),
    };
    (v, err)
}

/// The FALSE WORLD for a refusal: force `fname` back into the eligible set
/// (exactly what the compiler admitted before the fix) and emit it anyway.
fn force_emit(src: &str, fname: &str) -> Vec<u8> {
    let module = pyths_parser::parse(src).expect("parse");
    let mut analysis = analyze_module(&module);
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
    pyths_codegen_wasm::crm::finalize(&WasmEmitter::new().emit_module(&module, &analysis))
        .expect("splice")
}

fn assert_refused(src: &str, fname: &str, why: &str) {
    let (_, compiled, rejected) = admitted(src);
    assert!(
        !compiled.iter().any(|n| n == fname),
        "`{fname}` must be REFUSED from WASM (stays JS); compiled={compiled:?}"
    );
    let reason = rejected
        .iter()
        .find(|(n, _)| n == fname)
        .map(|(_, r)| r.clone())
        .unwrap_or_default();
    assert!(
        reason.contains(why),
        "`{fname}` refused for the wrong reason (want `{why}`): {reason}"
    );
}

fn assert_admitted_eq(src: &str, fname: &str, args: &[V], want: V) {
    let (wasm, compiled, rejected) = admitted(src);
    assert!(
        compiled.iter().any(|n| n == fname),
        "`{fname}` must stay WASM-ADMITTED; rejected={rejected:?}"
    );
    let ret_float = matches!(want, V::F(_));
    let (got, err) = run(&wasm, fname, args, ret_float);
    assert_eq!(err, 0, "`{fname}{args:?}` set __err_code {err}");
    match (got, want) {
        (V::F(g), V::F(w)) => assert!(
            g.to_bits() == w.to_bits(),
            "`{fname}{args:?}`: WASM {g} != CPython {w}"
        ),
        _ => assert_eq!(got, want, "`{fname}{args:?}`: WASM != CPython"),
    }
}

// ─────────────────────────────── #497 ──────────────────────────────────────

/// SPOT: every shape here PANICKED codegen on v0.2.9 (`pow import not
/// registered` / `math import index not registered`) — or, for `p11`, failed
/// WASM validation (a local first bound in a try body was never declared) —
/// and now compiles, validates and equals CPython. CPython values in comments.
#[test]
fn spot_497_math_and_pow_in_every_position_compile_and_equal_cpython() {
    let cases: &[(&str, &str, &[V], V)] = &[
        // `**` in a try body (the issue's reproducer): 2.0 ** 3.0 == 8.0
        (
            "def p(a: float, b: float) -> float:\n    try:\n        return a ** b\n    except ValueError:\n        return -1.0\n",
            "p",
            &[V::F(2.0), V::F(3.0)],
            V::F(8.0),
        ),
        // math.sqrt in a try body: sqrt(9.0) == 3.0
        (
            "import math\ndef p(a: float) -> float:\n    try:\n        return math.sqrt(a)\n    except ValueError:\n        return -1.0\n",
            "p",
            &[V::F(9.0)],
            V::F(3.0),
        ),
        // math.sqrt inside an `if` inside a try: sqrt(2.25) == 1.5
        (
            "import math\ndef p(a: float) -> float:\n    try:\n        if a > 0.0:\n            return math.sqrt(a)\n        return 0.0\n    except ValueError:\n        return -1.0\n",
            "p",
            &[V::F(2.25)],
            V::F(1.5),
        ),
        // `r = a ** b` in a try body: 1.5 ** 2.0 == 2.25
        (
            "def p(a: float, b: float) -> float:\n    r = 0.0\n    try:\n        r = a ** b\n    except ValueError:\n        r = -1.0\n    return r\n",
            "p",
            &[V::F(1.5), V::F(2.0)],
            V::F(2.25),
        ),
        // math.X only in an except HANDLER: raise -> fabs(-2.5) == 2.5
        (
            "import math\ndef p(a: float) -> float:\n    try:\n        if a < 0.0:\n            raise ValueError\n        return a\n    except ValueError:\n        return math.fabs(a)\n",
            "p",
            &[V::F(-2.5)],
            V::F(2.5),
        ),
        // math.X only in an `assert` test: assert passes, returns 4.0
        (
            "import math\ndef p(a: float) -> float:\n    assert math.sqrt(a) >= 0.0\n    return a\n",
            "p",
            &[V::F(4.0)],
            V::F(4.0),
        ),
        // `**` only in a LIST-literal element: [3.0 ** 2.0, 1.0][0] == 9.0
        (
            "def p(a: float) -> float:\n    xs = [a ** 2.0, 1.0]\n    return xs[0]\n",
            "p",
            &[V::F(3.0)],
            V::F(9.0),
        ),
        // `**=` in a try body: 2.0 ** 10.0 == 1024.0
        (
            "def p(a: float, b: float) -> float:\n    r = a\n    try:\n        r **= b\n    except ValueError:\n        r = -1.0\n    return r\n",
            "p",
            &[V::F(2.0), V::F(10.0)],
            V::F(1024.0),
        ),
        // `from math import sqrt` alias in a try body: sqrt(16.0) == 4.0
        (
            "from math import sqrt\ndef p(a: float) -> float:\n    try:\n        return sqrt(a)\n    except ValueError:\n        return -1.0\n",
            "p",
            &[V::F(16.0)],
            V::F(4.0),
        ),
        // a LOCAL first bound in a try body (previously undeclared → invalid WASM): 41 + 1
        (
            "def f(a: int) -> int:\n    try:\n        x = a + 1\n    except ValueError:\n        x = 0\n    return x\n",
            "f",
            &[V::I(41)],
            V::I(42),
        ),
        // two math calls in one try-body expression: sqrt(1.0) + atan2(1.0, 1.0)
        (
            "import math\ndef p(a: float) -> float:\n    r = 0.0\n    try:\n        r = math.sqrt(a) + math.atan2(a, 1.0)\n    except ValueError:\n        r = -1.0\n    return r\n",
            "p",
            &[V::F(1.0)],
            V::F(1.0 + std::f64::consts::FRAC_PI_4),
        ),
        // `**` inside a list literal that is itself subscripted: [2.0 ** 3.0][0] == 8.0
        (
            "def p(a: float) -> float:\n    return [a ** 3.0][0]\n",
            "p",
            &[V::F(2.0)],
            V::F(8.0),
        ),
    ];
    for (src, fname, args, want) in cases {
        let r = std::panic::catch_unwind(|| assert_admitted_eq(src, fname, args, *want));
        if let Err(e) = r {
            let msg = e
                .downcast_ref::<String>()
                .cloned()
                .or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string()))
                .unwrap_or_default();
            panic!("#497 SPOT failed for:\n{src}\n→ {msg}");
        }
    }
}

/// CLASS witness: `collect_math_imports` sees a `math.X(...)` call in EVERY
/// statement / expression position (incl. those the WASM path refuses today —
/// the collector must not be the thing that decides admission).
#[test]
fn collector_sees_every_position_497() {
    let positions: &[(&str, &str)] = &[
        (
            "try body",
            "try:\n    x = math.sqrt(a)\nexcept ValueError:\n    pass\n",
        ),
        (
            "handler",
            "try:\n    pass\nexcept ValueError:\n    x = math.sqrt(a)\n",
        ),
        (
            "try else",
            "try:\n    pass\nexcept ValueError:\n    pass\nelse:\n    x = math.sqrt(a)\n",
        ),
        (
            "finally",
            "try:\n    pass\nfinally:\n    x = math.sqrt(a)\n",
        ),
        (
            "while else",
            "while a < 0.0:\n    pass\nelse:\n    x = math.sqrt(a)\n",
        ),
        (
            "for else",
            "for i in range(3):\n    pass\nelse:\n    x = math.sqrt(a)\n",
        ),
        ("for iter", "for i in range(int(math.sqrt(a))):\n    pass\n"),
        ("while test", "while math.sqrt(a) < 0.0:\n    pass\n"),
        (
            "elif test",
            "if a < 0.0:\n    pass\nelif math.sqrt(a) > 1.0:\n    pass\n",
        ),
        (
            "else body",
            "if a < 0.0:\n    pass\nelse:\n    x = math.sqrt(a)\n",
        ),
        ("with", "with ctx:\n    x = math.sqrt(a)\n"),
        (
            "match case",
            "match a:\n    case 1:\n        x = math.sqrt(a)\n",
        ),
        (
            "match guard",
            "match a:\n    case 1 if math.sqrt(a) > 0.0:\n        pass\n",
        ),
        ("assert test", "assert math.sqrt(a) >= 0.0\n"),
        ("assert msg", "assert a >= 0.0, math.sqrt(a)\n"),
        ("raise arg", "raise ValueError(math.sqrt(a))\n"),
        ("list element", "xs = [math.sqrt(a)]\n"),
        ("tuple element", "t = (math.sqrt(a), 1.0)\n"),
        ("subscript index", "x = xs[int(math.sqrt(a))]\n"),
        ("store-target index", "xs[int(math.sqrt(a))] = 1.0\n"),
        ("augassign target", "xs[int(math.sqrt(a))] += 1.0\n"),
        ("attribute base", "x = (math.sqrt(a)).real\n"),
        ("dict value", "d = {1: math.sqrt(a)}\n"),
        ("lambda body", "g = lambda y: math.sqrt(y)\n"),
        ("comprehension", "xs = [math.sqrt(v) for v in ys]\n"),
        ("if-expression", "x = math.sqrt(a) if a > 0.0 else 0.0\n"),
        ("f-string", "s = f\"{math.sqrt(a)}\"\n"),
        ("keyword arg", "g(k=math.sqrt(a))\n"),
        ("compare chain", "b = 0.0 < math.sqrt(a) < 1.0\n"),
        ("return", "return math.sqrt(a)\n"),
        ("del target", "del xs[int(math.sqrt(a))]\n"),
    ];
    for (label, body) in positions {
        let indented: String = body.lines().map(|l| format!("    {l}\n")).collect();
        let src = format!("import math\ndef f(a: float) -> float:\n{indented}");
        let module = pyths_parser::parse(&src).unwrap_or_else(|e| panic!("{label}: parse {e:?}"));
        let body = module
            .body
            .iter()
            .find_map(|s| match &s.kind {
                StmtKind::FuncDef { body, .. } => Some(body.clone()),
                _ => None,
            })
            .unwrap();
        let mut imports = BTreeSet::new();
        collect_math_imports(&body, &mut imports, &HashMap::new());
        assert!(
            imports.contains("sqrt"),
            "#497: collect_math_imports missed `math.sqrt` in the {label} position"
        );
    }
}

// ─────────────────────────────── #488 ──────────────────────────────────────

/// SPOT: every augmented assignment with a container operand is REFUSED (stays
/// on the CPython-faithful JS path). On v0.2.9 these were admitted and returned
/// silent wrong values (`xs += [5]; return len(xs)` → 1, CPython 4) or trapped.
#[test]
fn spot_488_container_augassign_refused_every_op_and_target() {
    let why = "augmented assignment";
    let cases: &[&str] = &[
        // Name target, list += list (the issue): in-place extend
        "def f(xs: list[int], ys: list[int]) -> int:\n    xs += ys\n    return len(xs)\n",
        // local list target
        "def f(xs: list[int]) -> int:\n    zs = [0, 0]\n    zs += xs\n    return len(zs)\n",
        // list literal operand
        "def f(xs: list[int]) -> int:\n    xs += [5]\n    return xs[0]\n",
        // `*=` (in-place repetition)
        "def f(xs: list[int]) -> int:\n    xs *= 2\n    return len(xs)\n",
        // every other op on a list raises TypeError in CPython
        "def f(xs: list[int], ys: list[int]) -> int:\n    xs -= ys\n    return len(xs)\n",
        "def f(xs: list[int]) -> int:\n    xs += 1\n    return xs[0]\n",
        // scalar target, list operand (TypeError in CPython)
        "def f(a: int, xs: list[int]) -> int:\n    a += xs\n    return a\n",
        // float lists, and a `-> None` kernel
        "def f(xs: list[float], n: int) -> float:\n    zs = [0.0] * n\n    zs += xs\n    return zs[0]\n",
        "def f(xs: list[int], ys: list[int]) -> None:\n    xs += ys\n",
    ];
    for src in cases {
        let (_, compiled, rejected) = admitted(src);
        let hit = rejected.iter().any(|(n, r)| n == "f" && r.contains(why));
        let refused = !compiled.iter().any(|n| n == "f");
        // `a += xs` is refused either by #488 or by the pre-existing local-slot rule;
        // both keep it off WASM — the load-bearing fact is `refused`.
        assert!(
            refused,
            "#488: must be refused from WASM:\n{src}\nrejected={rejected:?}"
        );
        if !src.contains("a += xs") {
            assert!(hit, "#488: wrong refusal reason for:\n{src}\n{rejected:?}");
        }
    }
    // sibling: aug-assign to a name the function never binds (CPython
    // UnboundLocalError) was silently DROPPED by the emitter. It is now refused
    // by the definite-assignment guard in admission; the emitter's typed check
    // keeps its own no-slot refusal as defense in depth.
    assert_refused(
        "def f(a: int) -> int:\n    b += a\n    return a\n",
        "f",
        "UnboundLocalError",
    );
}

// ─────────────────────── definite assignment (#497 widening) ─────────────────

/// SPOT: a possibly-unbound local READ is refused (CPython raises
/// UnboundLocalError on that path; a zero-initialised WASM local would return 0).
/// The try shape is the one the #497 walker fix would otherwise newly admit.
#[test]
fn spot_definite_assignment_possibly_unbound_refused() {
    let why = "may be read before it is assigned";
    // the #497-widened try shape: CPython f(9) raises UnboundLocalError
    let try_shape = "def f(n: int) -> int:\n    try:\n        if n > 5:\n            raise ValueError\n        x = 1\n    except ValueError:\n        pass\n    return x\n";
    assert_refused(try_shape, "f", why);
    // pre-existing (v0.2.9 admitted, returned 0): if without else
    assert_refused(
        "def f(c: bool) -> int:\n    if c:\n        x = 1\n    return x\n",
        "f",
        why,
    );
    // loop may run zero times: CPython f(0) raises UnboundLocalError
    assert_refused(
        "def f(n: int) -> int:\n    for i in range(n):\n        last = i\n    return last\n",
        "f",
        why,
    );
    // read before the (later) assignment in the same block
    assert_refused(
        "def f(a: int) -> int:\n    y = x + a\n    x = 1\n    return y\n",
        "f",
        why,
    );
}

/// PAIRED NEGATIVE CONTROL (false world): emitted anyway, `if c: x = 1; return x`
/// returns 0 with no error where CPython raises UnboundLocalError.
#[test]
fn false_world_definite_assignment_returns_placeholder() {
    let src = "def f(c: bool) -> int:\n    if c:\n        x = 1\n    return x\n";
    let wasm = force_emit(src, "f");
    let (mut store, inst) = instance(&wasm);
    let f = inst.get_func(&store, "f").expect("export");
    let mut out = [wasmi::Val::I64(-1)];
    f.call(&mut store, &[wasmi::Val::I32(0)], &mut out)
        .expect("call");
    assert!(
        matches!(out[0], wasmi::Val::I64(0)),
        "the unguarded lowering returns the zero placeholder (CPython: UnboundLocalError): {:?}",
        out[0]
    );
}

/// PRECISION: definitely-assigned reads stay WASM-admitted and exact.
#[test]
fn precision_definite_assignment_stays_admitted() {
    // pre-initialised
    assert_admitted_eq(
        "def f(n: int) -> int:\n    x = 0\n    if n > 2:\n        x = 1\n    return x\n",
        "f",
        &[V::I(5)],
        V::I(1),
    );
    // assigned on every branch
    assert_admitted_eq(
        "def f(n: int) -> int:\n    if n > 2:\n        x = 1\n    elif n > 0:\n        x = 2\n    else:\n        x = 3\n    return x\n",
        "f",
        &[V::I(1)],
        V::I(2),
    );
    // try body + killing handler both bind `x`
    assert_admitted_eq(
        "def f(n: int) -> int:\n    a = [1, 2, 3]\n    try:\n        x = a[n]\n    except IndexError:\n        x = -1\n    return x\n",
        "f",
        &[V::I(10)],
        V::I(-1),
    );
    // a branch that returns does not need to bind
    assert_admitted_eq(
        "def f(n: int) -> int:\n    if n < 0:\n        return -1\n    else:\n        y = n * 2\n    return y\n",
        "f",
        &[V::I(4)],
        V::I(8),
    );
}

/// PRECISION: scalar augmented assignments (a local and a list ELEMENT) stay
/// WASM-admitted and exact — the #488 refusal is conditional on a container.
#[test]
fn precision_488_scalar_augassign_stays_admitted() {
    // total = 0; for v in range(n): total += v * v  → sum of squares 0..4 = 30
    assert_admitted_eq(
        "def f(n: int) -> int:\n    total = 0\n    for v in range(n):\n        total += v * v\n    return total\n",
        "f",
        &[V::I(5)],
        V::I(30),
    );
    // list ELEMENT aug-assign: a = [1, 2, 3]; a[1] += 10 → 12
    assert_admitted_eq(
        "def f(n: int) -> int:\n    a = [1, 2, 3]\n    a[1] += n\n    return a[1]\n",
        "f",
        &[V::I(10)],
        V::I(12),
    );
}

/// PAIRED NEGATIVE CONTROL (false world): force the refused `xs += [5]` back
/// onto WASM. Pre-#515-r4 the emitted code returned a wrong length (CPython: 4);
/// since r4 the emitter's operator table has no row for `list += list` either, so
/// the forced module holds the refusal's `unreachable` (a TRAP, never a value) —
/// the admission guard and the emit-time backstop agree. (The in-crate controls
/// `nc_515_r4_*` show the backstop is load-bearing.)
#[test]
fn false_world_488_unguarded_list_augassign_diverges_from_cpython() {
    let src = "def f(n: int) -> int:\n    xs = [1, 2, 3]\n    xs += [5]\n    return len(xs)\n";
    assert_refused(src, "f", "augmented assignment");
    let wasm = force_emit(src, "f");
    let (mut store, inst) = instance(&wasm);
    let f = inst.get_func(&store, "f").expect("export");
    let mut out = [wasmi::Val::I64(0)];
    let res = f.call(&mut store, &[V::I(0).to_wasmi()], &mut out);
    assert!(
        res.is_err(),
        "the forced lowering must TRAP (the emitter refuses), never return a value: {out:?}"
    );
}

// ─────────────────────────────── #445-interim ──────────────────────────────

const X1: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 5\n    try:\n        x = a[n]\n    except IndexError:\n        pass\n    return x\n";
const E1: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    total = 0\n    i = 0\n    try:\n        while i < n:\n            total = total + a[i] + 1\n            i = i + 1\n    except IndexError:\n        return -total\n    return total\n";
const S1: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    out = [7, 7, 7]\n    try:\n        out[0] = a[n]\n    except IndexError:\n        return out[0]\n    return -1\n";
const S3: &str = "def g(n: int) -> int:\n    a = [1, 2, 3]\n    return a[n]\n\ndef f(n: int) -> int:\n    out = [7, 7, 7]\n    try:\n        out[0] = g(n)\n    except IndexError:\n        return out[0]\n    return -1\n";
const NESTED: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        try:\n            x = a[n]\n        except ValueError:\n            x = 1\n    except IndexError:\n        x = -1\n    return x\n";

/// SPOT: the three #445 witnesses (store-with-dummy, loop-continues-after-error,
/// out-buffer write incl. the raising-callee variant) and a nested-try bypass
/// are REFUSED. CPython: X1(10) == 5, E1(5) == -9, S1(10) == 7, S3(10) == 7,
/// NESTED(10) == -1.
#[test]
fn spot_445_continuation_witnesses_refused() {
    for (src, label) in [
        (X1, "store-with-dummy"),
        (E1, "loop continues"),
        (S1, "out-buffer write"),
        (S3, "raising callee"),
        (NESTED, "nested try"),
    ] {
        let (_, compiled, rejected) = admitted(src);
        assert!(
            !compiled.iter().any(|n| n == "f"),
            "#445 {label}: `f` must be refused; rejected={rejected:?}"
        );
        assert!(
            rejected
                .iter()
                .any(|(n, r)| n == "f" && r.contains("placeholder value before dispatching")),
            "#445 {label}: wrong reason {rejected:?}"
        );
    }
    // the raising callee itself stays admitted (only the guarded caller is refused)
    let (_, compiled, _) = admitted(S3);
    assert!(
        compiled.iter().any(|n| n == "g"),
        "callee `g` must stay WASM"
    );
}

/// #515 / #445 ROOT FIX (PLAN_445 §2): the refused witnesses, emitted anyway (`force_emit`), now
/// EQUAL CPython: a raise site inside a try branches to the handler dispatch at the site, and a
/// nested try's unmatched error reaches the outer handler. (Before the root fix this was the
/// false world: each one diverged.) The interim refusal above stays (it is not widened here); the
/// in-crate `err_propagation_controls::nc_445_mutants_red` holds the paired RED mutants
/// (`RAISE_FALLTHROUGH_IN_TRY`, `NESTED_TRY_RETURN`, `POST_CALL_CHECK_OFF`).
#[test]
fn root_fix_445_force_emitted_witnesses_equal_cpython() {
    for (src, arg, want) in [
        (X1, 10, 5),
        (E1, 5, -9),
        (S1, 10, 7),
        (S3, 10, 7),
        (NESTED, 10, -1),
    ] {
        let (v, err) = run(&force_emit(src, "f"), "f", &[V::I(arg)], false);
        assert_eq!(
            (v, err),
            (V::I(want), 0),
            "root fix must equal CPython\n{src}"
        );
    }
}

/// PRECISION: the refusal is CONDITIONAL. Sound try shapes stay WASM-admitted
/// and equal CPython on both the normal and the error path.
#[test]
fn precision_445_sound_try_shapes_stay_admitted() {
    // (a) no err-setting op at all under a catching handler: 3 + 4
    let a = "def f(a: int, b: int) -> int:\n    x = 0\n    try:\n        x = a + b\n    except IndexError:\n        x = -1\n    return x\n";
    assert_admitted_eq(a, "f", &[V::I(3), V::I(4)], V::I(7));
    // (b) the handler overwrites the stored name before any read (the cve_15903
    // control): in bounds → 2, out of bounds → -1
    let b = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        x = a[n]\n    except IndexError:\n        x = -1\n    return x\n";
    assert_admitted_eq(b, "f", &[V::I(1)], V::I(2));
    assert_admitted_eq(b, "f", &[V::I(10)], V::I(-1));
    // (c) raise in TAIL position of an `if` under a try in a loop:
    //     sum of 0..5 except 2 (caught ValueError → -100 once) = 0+1-100+3+4 = -92
    let c = "def f(n: int) -> int:\n    total = 0\n    for i in range(n):\n        try:\n            if i == 2:\n                raise ValueError\n            total = total + i\n        except ValueError:\n            total = total - 100\n    return total\n";
    assert_admitted_eq(c, "f", &[V::I(5)], V::I(-92));
    // (d) a single subscript store whose index/value are site-free: the OOB store
    //     is SKIPPED, the handler runs → 1000 + untouched a == 1123
    let d = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    caught = 0\n    try:\n        a[n] = 999\n    except IndexError:\n        caught = 1\n    return caught * 1000 + a[0] * 100 + a[1] * 10 + a[2]\n";
    assert_admitted_eq(d, "f", &[V::I(10)], V::I(1123));
    // (e) a site the handler CANNOT catch: the IndexError propagates exactly as
    //     in CPython (err_code 3 = IndexError, no handler run).
    let e = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    v = 0\n    try:\n        v = a[n]\n    except ValueError:\n        v = -1\n    return v\n";
    let (wasm, compiled, rej) = admitted(e);
    assert!(
        compiled.iter().any(|n| n == "f"),
        "(e) must stay admitted: {rej:?}"
    );
    let (_, err) = run(&wasm, "f", &[V::I(10)], false);
    assert_eq!(
        err,
        pyths_hir::GenRaise::ListIndex.code(),
        "(e) must propagate the generated IndexError (#565 `list_index`) like CPython"
    );
}

/// Self-review r1 tightening: the continuation after a site must be TOTAL on the
/// placeholder. `x = 10 // a[n]` (handler kills `x`) was admitted by the first
/// cut of the guard and TRAPS on the dummy 0 (`i64.div_s`) where CPython runs the
/// handler; a non-err user call on the placeholder is refused for the same reason
/// (it may loop on it). CPython: `f(10) == -1`.
#[test]
fn spot_445_division_or_user_call_on_placeholder_refused() {
    let div = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        x = 10 // a[n]\n    except IndexError:\n        x = -1\n    return x\n";
    assert_refused(div, "f", "placeholder value before dispatching");
    let aug = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 100\n    try:\n        x //= a[n]\n    except IndexError:\n        x = -1\n    return x\n";
    assert_refused(aug, "f", "placeholder value before dispatching");
    let call = "def h(k: int) -> int:\n    return k + 1\n\ndef f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        x = a[n] + h(n)\n    except IndexError:\n        x = -1\n    return x\n";
    assert_refused(call, "f", "placeholder value before dispatching");
    // #515 / #445 root fix: emitted anyway, the site stops evaluation before the division ever
    // sees a placeholder, so the handler runs as in CPython (-1); likewise the call shape
    for src in [div, aug, call] {
        let (v, err) = run(&force_emit(src, "f"), "f", &[V::I(10)], false);
        assert_eq!(
            (v, err),
            (V::I(-1), 0),
            "root fix must equal CPython\n{src}"
        );
    }
    // precision: the same shape WITHOUT the division stays admitted (b-control above)
}

// ─────────────────────── F-EXC-2: injective exception codes ──────────────────

const FEXC2: &str = "def g(a: int) -> int:\n    try:\n        if a < 0:\n            raise Exception\n        return a\n    except RuntimeError:\n        return -1\n";
const FEXC2_SUB: &str = "class E(ValueError):\n    pass\n\nclass F(E):\n    pass\n\ndef f(a: int) -> int:\n    try:\n        if a < 0:\n            raise F\n        return a\n    except ValueError:\n        return -1\n";

/// SPOT (F-EXC-2): `except RuntimeError` must NOT catch `raise Exception`.
/// CPython: `g(-5)` raises Exception (uncaught). v0.2.9: both shared code 7, so
/// the handler ran and `g(-5)` returned -1 — a silent wrong value.
#[test]
fn spot_fexc2_runtimeerror_handler_does_not_catch_exception() {
    let (wasm, compiled, rej) = admitted(FEXC2);
    assert!(compiled.iter().any(|n| n == "g"), "{rej:?}");
    let (_, err) = run(&wasm, "g", &[V::I(-5)], false);
    assert_eq!(
        err,
        pyths_hir::exception_code("Exception").unwrap(),
        "`raise Exception` must propagate as Exception, not be caught by `except RuntimeError`"
    );
    // precision: `except RuntimeError` still catches `raise RuntimeError`
    let rt = FEXC2.replace("raise Exception", "raise RuntimeError");
    assert_admitted_eq(&rt, "g", &[V::I(-5)], V::I(-1));
    // and the codes are distinct in the one table
    assert_ne!(
        pyths_hir::exception_code("Exception"),
        pyths_hir::exception_code("RuntimeError")
    );
}

/// SPOT (F-EXC-2 dispatch arm): a handler for a base class catches a registered
/// user subclass, transitively. CPython: `f(-5) == -1` (F <: E <: ValueError).
/// v0.2.9: the handler compared only ValueError's own code, so the error escaped.
#[test]
fn spot_fexc2_base_handler_catches_user_subclass() {
    // a class of the module: the compiler makes no kernel; one an earlier compiler made still dispatches so
    assert_refused(FEXC2_SUB, "f", pyths_hir::OWN_EXC_KEY);
    let earlier = |src: &str| {
        let m = pyths_parser::parse(src).expect("parse");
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
        pyths_codegen_wasm::crm::finalize(&o.wasm).expect("splice")
    };
    let wasm = earlier(FEXC2_SUB);
    assert_eq!(run(&wasm, "f", &[V::I(-5)], false), (V::I(-1), 0));
    assert_eq!(run(&wasm, "f", &[V::I(4)], false), (V::I(4), 0));
    // negative precision: `except KeyError` does NOT catch it (propagates, code >= 100)
    let wasm = earlier(&FEXC2_SUB.replace("except ValueError", "except KeyError"));
    let (_, err) = run(&wasm, "f", &[V::I(-5)], false);
    assert!(
        err >= 100,
        "a KeyError handler must not catch a ValueError subclass (err={err})"
    );
}

// ─────────────── fable r1 SHOULD-FIX-1: overflow/trap after a site ────────────

const A22: &str = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        x = (a[n] - 3) * 4611686018427387904\n    except IndexError:\n        x = -1\n    return x\n";

/// SPOT: an overflow-checked op evaluated on the placeholder AFTER a site is
/// refused. CPython `f(10) == -1` (the IndexError is raised first); the WASM path
/// overflowed on `(0 - 3) * 2**62` → OverflowError / trap.
#[test]
fn spot_445_overflow_after_site_refused() {
    assert_refused(A22, "f", "placeholder value before dispatching");
    let aug = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        x += (a[n] - 3) * 4611686018427387904\n    except IndexError:\n        x = -1\n    return x\n";
    assert_refused(aug, "f", "placeholder value before dispatching");
    let neg = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        x = -a[n] + 1\n    except IndexError:\n        x = -1\n    return x\n";
    assert_refused(neg, "f", "placeholder value before dispatching");
    // precision: arithmetic evaluated BEFORE the site (the index) and a bare site
    // stay admitted: a[n - 1] with n=2 → 2; out of bounds → handler → -1.
    let before = "def f(n: int) -> int:\n    a = [1, 2, 3]\n    x = 0\n    try:\n        x = a[n - 1]\n    except IndexError:\n        x = -1\n    return x\n";
    assert_admitted_eq(before, "f", &[V::I(2)], V::I(2));
    assert_admitted_eq(before, "f", &[V::I(10)], V::I(-1));
}

/// #515 / #445 ROOT FIX: emitted anyway, A22 now returns CPython's -1 at n = 10 (the site stops
/// before the overflow-checked multiply ever sees the placeholder); no `__ovf`.
#[test]
fn root_fix_445_overflow_after_site_equals_cpython() {
    let wasm = force_emit(A22, "f");
    assert_eq!(run(&wasm, "f", &[V::I(10)], false), (V::I(-1), 0));
    let (mut store, inst) = instance(&wasm);
    let f = inst.get_func(&store, "f").unwrap();
    let mut out = [wasmi::Val::I64(0)];
    f.call(&mut store, &[wasmi::Val::I64(10)], &mut out)
        .unwrap();
    let ovf = inst
        .get_global(&store, "__ovf")
        .map(|g| matches!(g.get(&store), wasmi::Val::I32(v) if v != 0))
        .unwrap_or(false);
    assert!(!ovf, "no overflow is reached past the site");
}

/// SPOT for a rewritten collector (fable r1 control gap): `raise` ONLY in a
/// loop-`else` must still bring up the error channel (`body_uses_errors`), so
/// the raise surfaces as ValueError (code 1). CPython: `f(0)` raises ValueError.
#[test]
fn spot_497_raise_only_in_loop_else_sets_error_channel() {
    let src = "def f(n: int) -> int:\n    for i in range(n):\n        if i > 100:\n            break\n    else:\n        raise ValueError\n    return n\n";
    let (wasm, compiled, rej) = admitted(src);
    assert!(compiled.iter().any(|n| n == "f"), "{rej:?}");
    let (_, err) = run(&wasm, "f", &[V::I(0)], false);
    assert_eq!(
        err, 1,
        "raise in the loop-else must set ValueError (code 1)"
    );
}

// ───────────── fable r2 BLOCKER-1 + the loop-state class found alongside ─────

/// SPOT: a list literal containing another list literal is REFUSED. v0.2.9
/// admitted it and returned garbage: `[[1, 2], [3, 4]][1][1]` gave 8589934594
/// (CPython 4), and `[len([1, 2, 3]), 9][0]` gave 1 (CPython 3).
#[test]
fn spot_nested_list_literal_refused() {
    let why = "nested list";
    for src in [
        "def f(i: int, j: int) -> int:\n    a = [[1, 2], [3, 4]]\n    return a[i][j]\n",
        "def f(i: int, j: int) -> int:\n    a = [[1, 2], [3, 4]]\n    x = 9\n    try:\n        x = a[i][j]\n    except IndexError:\n        x = -1\n    return x\n",
        "def f(i: int) -> int:\n    a = [len([1, 2, 3]), 9]\n    return a[i]\n",
        "def f(n: int, i: int) -> int:\n    a = [len([0] * n), 3]\n    return a[i]\n",
        "def f(i: int, j: int) -> int:\n    a = [[1, 2]] * 2\n    return a[i][j]\n",
    ] {
        assert_refused(src, "f", why);
    }
    // precision: a list of list PARAMS / of subscripts, and sibling literals, stay
    // admitted and exact.
    assert_admitted_eq(
        "def f(i: int) -> int:\n    b = [10, 20][i] + [30, 40][i]\n    return b\n",
        "f",
        &[V::I(1)],
        V::I(60),
    );
    assert_admitted_eq(
        "def f(n: int, i: int) -> int:\n    a = [7] * len([1] * n)\n    return a[i] * 10 + len(a)\n",
        "f",
        &[V::I(3), V::I(2)],
        V::I(73),
    );
}

/// SPOT (root fix): nested `for … in <list>` loops each keep their OWN list
/// pointer (`__for_p_<var>`). v0.2.9 shared `str_temps[1]`, so the outer loop
/// iterated the inner list: `for x in [5, 6, 7]: for y in [1, 2]: t += x*y`
/// gave 21 (CPython 54).
#[test]
fn spot_nested_for_list_loops_equal_cpython() {
    assert_admitted_eq(
        "def f(n: int) -> int:\n    t = 0\n    for x in [n, n + 1, n + 2]:\n        for y in [1, 2]:\n            t = t + x * y\n    return t\n",
        "f",
        &[V::I(5)],
        V::I(54),
    );
    assert_admitted_eq(
        "def f(n: int) -> int:\n    xs = [1, 2, 3]\n    ys = [7, 8, 9, 10]\n    t = 0\n    for x in xs:\n        for y in ys:\n            t = t + x * 10 + y\n    return t + n\n",
        "f",
        &[V::I(0)],
        V::I(342),
    );
}

/// SPOT (root fix): the `for … in range(…)` loop variable is no longer the
/// iteration counter. CPython: after a normal exit it holds the LAST value
/// (`range(3)` → 2); a zero-trip loop leaves it unchanged (-7); a rebind in the
/// body does not disturb the iteration. v0.2.9 gave 3 / 0 / wrong sums.
#[test]
fn spot_range_loop_variable_semantics_equal_cpython() {
    let after =
        "def f(n: int) -> int:\n    i = -7\n    for i in range(n):\n        pass\n    return i\n";
    assert_admitted_eq(after, "f", &[V::I(3)], V::I(2));
    assert_admitted_eq(after, "f", &[V::I(0)], V::I(-7));
    let step = "def f(n: int) -> int:\n    i = -7\n    for i in range(10, n, -3):\n        pass\n    return i\n";
    assert_admitted_eq(step, "f", &[V::I(0)], V::I(1));
    // body rebinding (`i = i * 2`, then `continue`): CPython sums 0+2+4 = 6
    let rebind = "def f(n: int) -> int:\n    t = 0\n    for i in range(n):\n        i = i * 2\n        if i > 4:\n            continue\n        t = t + i\n    return t\n";
    assert_admitted_eq(rebind, "f", &[V::I(6)], V::I(6));
}

/// SPOT: a nested loop reusing the ENCLOSING loop's variable name is refused
/// (the iteration state is keyed by name). CPython `f(3, 2) == 303`; v0.2.9
/// returned 1.
#[test]
fn spot_same_name_nested_loop_refused() {
    let src = "def f(n: int, m: int) -> int:\n    t = 0\n    for i in range(n):\n        t = t + i * 100\n        for i in range(m):\n            t = t + i\n    return t\n";
    assert_refused(src, "f", "nested loop reuses the loop variable");
    // false world: force-emitted it diverges
    let wasm = force_emit(src, "f");
    let r = std::panic::catch_unwind(|| run(&wasm, "f", &[V::I(3), V::I(2)], false));
    assert!(
        r.is_err() || r.as_ref().is_ok_and(|(v, _)| *v != V::I(303)),
        "the unguarded same-name nesting must diverge from CPython (303)"
    );
    // precision: SIBLING (non-nested) loops over the same name stay admitted
    assert_admitted_eq(
        "def f(n: int) -> int:\n    t = 0\n    for i in range(n):\n        t = t + i\n    for i in range(n):\n        t = t + i * 10\n    return t\n",
        "f",
        &[V::I(4)],
        V::I(66),
    );
}

// ───────────── fable r3 BLOCKER-1: the shared-scratch class, closed at the root ─────────────

/// SPOT (fable r3 BLOCKER-1): a list-producing element (`xs * 2`) inside a list
/// literal. The literal's base pointer used to live in the shared `str_temps[0]`,
/// which `emit_list_repeat` overwrote: `[n, len(xs * 2)]` evaluated to `xs`
/// itself (v0.2.9: 1 vs CPython 5), and `[len(xs * 2), n]` stored `n` into
/// `xs[1]` (v0.2.9: xs became [1, 5, 3]). CPython values are spelled out.
#[test]
fn spot_list_repeat_inside_list_literal_equals_cpython() {
    let a = "def f(n: int, i: int) -> int:\n    xs = [1, 2, 3]\n    a = [n, len(xs * 2)]\n    return a[i] * 1000 + xs[1]\n";
    assert_admitted_eq(a, "f", &[V::I(5), V::I(0)], V::I(5002));
    assert_admitted_eq(a, "f", &[V::I(5), V::I(1)], V::I(6002));
    // the element ORDER case that wrote through to `xs[1]`
    let b = "def f(n: int, i: int) -> int:\n    xs = [1, 2, 3]\n    a = [len(xs * 2), n]\n    return a[i] * 1000 + xs[1]\n";
    assert_admitted_eq(b, "f", &[V::I(5), V::I(0)], V::I(6002));
    assert_admitted_eq(b, "f", &[V::I(5), V::I(1)], V::I(5002));
    // deeper: repeats nested inside a repeat count inside a literal element
    let c = "def f(n: int) -> int:\n    xs = [1, 2]\n    a = [n, len(xs * len(xs * 2)), len(xs * 3) + n]\n    return a[0] * 10000 + a[1] * 100 + a[2]\n";
    assert_admitted_eq(c, "f", &[V::I(4)], V::I(40810));
}

/// ROOT-FIX witness: the nested literal the r2 fold REFUSES at admission is now
/// also lowered correctly (each literal owns a per-depth save slot), so the
/// admission refusal is defense in depth, not the only line. CPython: f(1, 1) == 4.
#[test]
fn root_fix_nested_list_literal_force_emit_equals_cpython() {
    let src = "def f(i: int, j: int) -> int:\n    a = [[1, 2], [3, 4]]\n    return a[i][j]\n";
    assert_refused(src, "f", "nested list");
    let wasm = force_emit(src, "f");
    for (i, j, want) in [(0, 0, 1), (0, 1, 2), (1, 0, 3), (1, 1, 4)] {
        let (v, err) = run(&wasm, "f", &[V::I(i), V::I(j)], false);
        assert_eq!((v, err), (V::I(want), 0), "a[{i}][{j}]");
    }
}

/// BOUNDARY TEST (fable r3 SHOULD-FIX-1, hardened per fable r4 SHOULD-FIX-1):
/// EVERY function in `crates/pyths_codegen_wasm/src/` that touches the shared
/// scratch pool `str_temps` — in ANY access form: a literal index, `.first()`,
/// `.get(i)`, a variable index, or an ALIAS / whole-vector binding such as
/// `let t = &ctx.str_temps; … t[0]` — is pinned here with its disposition.
/// A new user fails `shared_scratch_users_are_pinned` until it is classified:
///   * `protected:` — writes its scratch slots only AFTER every child expression
///     is emitted (children live in a per-depth save slot); each protected row
///     names its NEGATIVE CONTROL test (a SPOT that goes RED if the protection
///     is removed — drilled in `review/…-negative-controls-*.md`).
///   * `refused:` — its construct is refused at admission; the witness is in
///     `shared_scratch_refused_users_have_witnesses`.
///   * `infra:` — declares / allocates / enumerates the pool's local indices and
///     holds NO value; checked mechanically (only the `decl`/`alloc`/`enumerate`
///     forms are allowed on an infra row, so an alias cannot hide under it).
///
/// Set equality on names cannot see a DISPOSITION change of an existing row —
/// that is what each row's control / witness is for.
const SHARED_SCRATCH_USERS: &[(&str, &str)] = &[
    (
        "emit_list_repeat",
        "protected: children via a per-depth save slot; str_temps[0]/[1] set only after \
         both children -- control: control_list_repeat_protected_row",
    ),
    ("emit_closure_alloc", "refused: lambda"),
    // #515 r1: `emit_stmt`'s tuple unpacking no longer borrows `str_temps[0]` (it holds the
    // tuple pointer in its own `StorePool` slot), so its row is gone.
    ("emit_dict_literal", "refused: dict literal"),
    ("emit_tuple_literal", "refused: tuple literal"),
    ("emit_call", "refused: list .append / .pop methods"),
    // A.4 A4-R (D-A8): the dormant `[len][bytes]` str helpers that touched the pool
    // (emit_fstring, emit_string_concat[_from_temps], _eq, _index, _case, _startswith, _endswith,
    // _find) are DELETED; the view lowerings (`str_lower.rs`) use their own per-depth `sv` pool.
    (
        "emit_map",
        "refused: map builtin (not on the numeric-kernel whitelist)",
    ),
    (
        "emit_filter",
        "refused: filter builtin (not on the numeric-kernel whitelist)",
    ),
    (
        "emit_reduce",
        "refused: reduce builtin (not on the numeric-kernel whitelist)",
    ),
    (
        "emit_sorted",
        "refused: sorted builtin (not on the numeric-kernel whitelist)",
    ),
    ("<struct FuncContext>", "infra: field declaration"),
    ("emit_function", "infra: field init + slot allocation"),
    ("emit_lambda_function", "infra: field init"),
    // A.4 A4-R: the wrapper's empty context (no body: the pool is never read)
    ("bare", "infra: field init"),
    ("scratch_pool_indices", "infra: enumerates local indices"),
];

type Touches = std::collections::BTreeMap<String, BTreeSet<String>>;

/// Strip `//` and `/* */` comments, keeping string / char literals intact and
/// preserving line structure (so offsets map back to lines).
fn strip_rust_comments(src: &str) -> String {
    let b: Vec<char> = src.chars().collect();
    let mut out = String::with_capacity(src.len());
    let (mut i, mut in_str, mut in_block) = (0usize, false, 0usize);
    while i < b.len() {
        let c = b[i];
        let n = b.get(i + 1).copied();
        if in_block > 0 {
            if c == '*' && n == Some('/') {
                in_block -= 1;
                i += 2;
            } else {
                if c == '\n' {
                    out.push('\n');
                }
                i += 1;
            }
            continue;
        }
        if in_str {
            out.push(c);
            if c == '\\' {
                if let Some(n) = n {
                    out.push(n);
                }
                i += 2;
                continue;
            }
            if c == '"' {
                in_str = false;
            }
            i += 1;
            continue;
        }
        match (c, n) {
            ('/', Some('/')) => {
                while i < b.len() && b[i] != '\n' {
                    i += 1;
                }
            }
            ('/', Some('*')) => {
                in_block += 1;
                i += 2;
            }
            ('"', _) => {
                in_str = true;
                out.push(c);
                i += 1;
            }
            // char literal `'"'` / `'\''` (not a lifetime): copy verbatim
            ('\'', Some(x)) if b.get(i + 2) == Some(&'\'') || x == '\\' => {
                let end = (if x == '\\' { i + 4 } else { i + 3 }).min(b.len());
                out.extend(&b[i..end]);
                i = end;
            }
            _ => {
                out.push(c);
                i += 1;
            }
        }
    }
    out
}

/// The name of the item a line opens (`fn`, or a `<struct X>`-style item), any
/// visibility (`pub`, `pub(crate)`, `pub(super)`) and qualifiers
/// (`const`/`unsafe`/`async`/`extern "C"`).
fn item_header(line: &str) -> Option<String> {
    let mut t = line.trim_start();
    if let Some(r) = t.strip_prefix("pub(") {
        t = r.split_once(')').map_or(r, |(_, rest)| rest).trim_start();
    } else if let Some(r) = t.strip_prefix("pub ") {
        t = r.trim_start();
    }
    loop {
        let before = t;
        for q in ["const ", "unsafe ", "async ", "extern \"C\" ", "default "] {
            if let Some(r) = t.strip_prefix(q) {
                t = r.trim_start();
            }
        }
        if t == before {
            break;
        }
    }
    let ident = |s: &str| -> String {
        s.trim_start()
            .chars()
            .take_while(|c| c.is_alphanumeric() || *c == '_')
            .collect()
    };
    if let Some(r) = t.strip_prefix("fn ") {
        return Some(ident(r));
    }
    for kw in ["struct", "enum", "trait", "mod", "union", "impl"] {
        if let Some(r) = t.strip_prefix(kw) {
            if r.starts_with([' ', '<']) {
                let r = if kw == "impl" && r.starts_with('<') {
                    r.split_once('>').map_or(r, |(_, x)| x)
                } else {
                    r
                };
                return Some(format!("<{kw} {}>", ident(r)));
            }
        }
    }
    None
}

/// The access form of one `str_temps` token, from the text that follows it
/// (whitespace / newlines skipped, so rustfmt's `ctx\n.str_temps\n.first()`
/// is still seen).
fn scratch_access_form(after: &str) -> String {
    let a = after.trim_start();
    let lit_then = |r: &str, close: char| -> Option<String> {
        let r = r.trim_start();
        let d: String = r.chars().take_while(|c| c.is_ascii_digit()).collect();
        (!d.is_empty() && r[d.len()..].trim_start().starts_with(close)).then_some(d)
    };
    if let Some(r) = a.strip_prefix('[') {
        return lit_then(r, ']').map_or("index-var".into(), |d| format!("slot {d}"));
    }
    if let Some(r) = a.strip_prefix('.') {
        let r = r.trim_start();
        if r.starts_with("first()") {
            return "slot 0".into();
        }
        if let Some(g) = r.strip_prefix("get(") {
            return lit_then(g, ')').map_or("index-var".into(), |d| format!("slot {d}"));
        }
        if r.starts_with("push(") {
            return "alloc".into();
        }
        if r.starts_with("iter()") {
            return "enumerate".into();
        }
        return "opaque".into();
    }
    if a.starts_with(':') && !a.starts_with("::") {
        return "decl".into();
    }
    // `&ctx.str_temps;` alias binding, passed whole as an argument, … —
    // conservatively a potential slot-0 user.
    "opaque".into()
}

/// Every `str_temps` token in `src`, grouped by enclosing item → access forms.
fn scratch_touches(src: &str) -> Touches {
    let clean = strip_rust_comments(src);
    let mut owner_of_line = Vec::new();
    let mut cur = String::from("<file>");
    for line in clean.lines() {
        if let Some(h) = item_header(line) {
            cur = h;
        }
        owner_of_line.push(cur.clone());
    }
    let is_ident = |c: char| c.is_alphanumeric() || c == '_';
    let mut out = Touches::new();
    for (off, tok) in clean.match_indices("str_temps") {
        let rest = &clean[off + tok.len()..];
        let pre = clean[..off].chars().next_back();
        if pre.is_some_and(is_ident) || rest.chars().next().is_some_and(is_ident) {
            continue;
        }
        let line = clean[..off].matches('\n').count();
        out.entry(owner_of_line[line].clone())
            .or_default()
            .insert(scratch_access_form(rest));
    }
    out
}

/// Every `.rs` file under the crate's `src/` (recursively).
fn crate_src_files() -> Vec<std::path::PathBuf> {
    let mut stack = vec![std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src")];
    let mut files = Vec::new();
    while let Some(d) = stack.pop() {
        for e in std::fs::read_dir(&d).expect("read src dir") {
            let p = e.expect("dir entry").path();
            if p.is_dir() {
                stack.push(p);
            } else if p.extension().is_some_and(|x| x == "rs") {
                files.push(p);
            }
        }
    }
    files
}

fn shared_scratch_users_in_source() -> Touches {
    let mut all = Touches::new();
    for f in crate_src_files() {
        let src = std::fs::read_to_string(&f).expect("read src file");
        for (k, v) in scratch_touches(&src) {
            all.entry(k).or_default().extend(v);
        }
    }
    all
}

/// Violations of the pin table against a found set: unpinned touchers, stale
/// rows, unknown dispositions, and non-infra forms hiding under an `infra:` row.
fn scratch_pin_violations(found: &Touches, table: &[(&str, &str)]) -> Vec<String> {
    let mut v = Vec::new();
    let pinned: std::collections::BTreeMap<&str, &str> = table.iter().copied().collect();
    for (f, forms) in found {
        match pinned.get(f.as_str()) {
            None => v.push(format!("UNPINNED {f} {forms:?}")),
            Some(d) if d.starts_with("infra:") => {
                let bad: Vec<_> = forms
                    .iter()
                    .filter(|x| !matches!(x.as_str(), "decl" | "alloc" | "enumerate"))
                    .collect();
                if !bad.is_empty() {
                    v.push(format!("INFRA-HIDES-USE {f} {bad:?}"));
                }
            }
            Some(d) if d.starts_with("protected:") || d.starts_with("refused:") => {}
            Some(d) => v.push(format!("BAD-DISPOSITION {f}: {d}")),
        }
    }
    for (f, _) in table {
        if !found.contains_key(*f) {
            v.push(format!("STALE {f}"));
        }
    }
    v
}

#[test]
fn shared_scratch_users_are_pinned() {
    let found = shared_scratch_users_in_source();
    let violations = scratch_pin_violations(&found, SHARED_SCRATCH_USERS);
    assert!(
        violations.is_empty(),
        "a function now touches the shared `str_temps` scratch pool (or stopped): classify it in \
         SHARED_SCRATCH_USERS (protected + control, refused + witness, or infra): {violations:?}\n\
         found={found:?}"
    );
    // non-vacuity: the scanner sees the known slot-0 user, the ALIAS user, and
    // NOT the list literal (root-fixed onto a per-depth save slot)
    assert!(found["emit_list_repeat"].contains("slot 0"));
    // (the ALIAS form, `let t = &ctx.str_temps; t[0]`, had one real user, the deleted dormant
    // `emit_string_concat_from_temps`; its detection is pinned by the synthetic control below)
    assert!(!found.contains_key("emit_list_literal"));
}

/// PAIRED NEGATIVE CONTROL for the boundary scanner (fable r4 SHOULD-FIX-1): a
/// synthetic source in every escape spelling the r4 review listed MUST be
/// detected and reported as unpinned. If alias / `.get(0)` / variable-index /
/// qualified-`fn` / multi-line detection is removed, this goes RED.
#[test]
fn shared_scratch_scanner_detects_alias_and_every_spelling() {
    let synthetic = r#"
pub(crate) struct FuncContext { pub str_temps: Vec<u32> }
impl E {
    // a comment naming str_temps[0] is NOT a use; nor is /* str_temps[0] */ this
    pub(super) fn emit_alias(ctx: &mut FuncContext) -> u32 {
        let t = &ctx.str_temps;
        t[0]
    }
    unsafe fn emit_get0(ctx: &FuncContext) -> u32 { ctx.str_temps.get(0).copied().unwrap_or(0) }
    const fn emit_multiline(ctx: &FuncContext) -> u32 {
        *ctx
            .str_temps
            .first()
            .unwrap()
    }
    fn emit_var(ctx: &FuncContext, i: usize) -> u32 { ctx.str_temps[i] }
    fn emit_infra_liar(ctx: &mut FuncContext) { ctx.str_temps.push(1); let t = &ctx.str_temps; }
    fn emit_clean(s: &str) -> bool { s == "//" && '"' == '"' }
}
"#;
    let found = scratch_touches(synthetic);
    let forms = |f: &str| found.get(f).cloned().unwrap_or_default();
    let one = |s: &str| BTreeSet::from([s.to_string()]);
    assert!(
        forms("emit_alias").contains("opaque"),
        "alias not detected: {found:?}"
    );
    assert_eq!(forms("emit_get0"), one("slot 0"));
    assert_eq!(forms("emit_multiline"), one("slot 0"));
    assert_eq!(forms("emit_var"), one("index-var"));
    assert!(
        !found.contains_key("emit_clean") && !found.contains_key("<impl E>"),
        "comment/string mis-detected: {found:?}"
    );
    let table = [
        ("<struct FuncContext>", "infra: field declaration"),
        ("emit_infra_liar", "infra: allocation"),
    ];
    let v = scratch_pin_violations(&found, &table);
    for f in ["emit_alias", "emit_get0", "emit_multiline", "emit_var"] {
        assert!(
            v.iter().any(|x| x.starts_with("UNPINNED") && x.contains(f)),
            "{f} must be reported UNPINNED: {v:?}"
        );
    }
    assert!(
        v.iter()
            .any(|x| x.starts_with("INFRA-HIDES-USE emit_infra_liar")),
        "an alias under an infra row must be reported: {v:?}"
    );
    assert_eq!(v.len(), 5, "exactly the 5 synthetic violations: {v:?}");
}

/// NEGATIVE CONTROL for the PROTECTED row `emit_list_repeat` (fable r4
/// SHOULD-FIX-2): a repeat whose COUNT contains another repeat of a DIFFERENT
/// list. The inner repeat leaves `str_temps[0]` = the inner list; if the outer
/// source pointer were held in `str_temps[0]` across the count (instead of its
/// per-depth save slot), the outer repeat would copy the INNER list — a silent
/// wrong value. Drilled RED in `review/…-negative-controls-*.md`. CPython
/// values spelled out.
#[test]
fn control_list_repeat_protected_row() {
    assert_admitted_eq(
        "def f(n: int, i: int) -> int:\n    a = [7] * len([1] * n)\n    return a[i] * 10 + len(a)\n",
        "f",
        &[V::I(3), V::I(2)],
        V::I(73),
    );
    assert_admitted_eq(
        "def f(n: int) -> int:\n    xs = [4, 5]\n    ys = [9]\n    a = xs * len(ys * n)\n    return a[0] * 100 + a[1] * 10 + len(a)\n",
        "f",
        &[V::I(2)],
        V::I(454),
    );
}

/// The REFUSED users' witnesses: each construct is refused at admission, so the
/// emitter holding `str_temps[0]` is unreachable from admitted code.
#[test]
fn shared_scratch_refused_users_have_witnesses() {
    for (src, what) in [
        (
            "def f(n: int) -> int:\n    g = lambda k: k + n\n    return g(1)\n",
            "lambda",
        ),
        (
            "def f(n: int) -> int:\n    a, b = n, n\n    return a\n",
            "tuple unpack",
        ),
        (
            "def f(n: int) -> int:\n    d = {1: n}\n    return n\n",
            "dict literal",
        ),
        (
            "def f(n: int) -> int:\n    t = (n, 1)\n    return n\n",
            "tuple literal",
        ),
        (
            "def f(n: int) -> int:\n    xs = [1, 2]\n    xs.append(n)\n    return xs[0]\n",
            "append",
        ),
        (
            "def f(n: int) -> int:\n    xs = [1, 2]\n    return xs.pop()\n",
            "pop",
        ),
        (
            "def f(n: int) -> int:\n    s = f\"{n}\"\n    return n\n",
            "f-string",
        ),
        (
            "def f(n: int) -> int:\n    s = \"ab\"\n    return n\n",
            "str literal",
        ),
        ("def f(s: str) -> int:\n    return len(s)\n", "str param"),
        (
            "def f(n: int) -> int:\n    xs = [3, 1, n]\n    ys = sorted(xs)\n    return ys[0]\n",
            "sorted",
        ),
        (
            "def g(k: int) -> int:\n    return k + 1\n\ndef f(n: int) -> int:\n    ys = map(g, [3, 1, n])\n    return ys[0]\n",
            "map",
        ),
        (
            "def g(k: int) -> bool:\n    return k > 1\n\ndef f(n: int) -> int:\n    ys = filter(g, [3, 1, n])\n    return ys[0]\n",
            "filter",
        ),
        (
            "def g(a: int, k: int) -> int:\n    return a + k\n\ndef f(n: int) -> int:\n    return reduce(g, [3, 1, n], 0)\n",
            "reduce",
        ),
    ] {
        let (_, compiled, rejected) = admitted(src);
        assert!(
            !compiled.iter().any(|n| n == "f"),
            "shared-scratch witness `{what}` must be refused at admission: {rejected:?}"
        );
    }
}
