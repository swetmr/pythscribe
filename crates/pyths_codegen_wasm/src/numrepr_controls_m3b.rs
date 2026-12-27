//! #493a A-M3b paired controls (validation d′, V6): THE scalar op table (`numrepr_table`, plan 4.1)
//! and the #534-independent guards (D5p / C.19 / D5b / C.11 / D10), driven in-crate through the
//! SHIPPED codegen (`codegen_wasm`) and run under wasmi with host `math` imports that follow the
//! ECMAScript semantics every shipped host uses (so a dropped guard shows the host's value). Each
//! SPOT is paired with a `cfg(test)` mutant that must turn it RED:
//!
//!   * NC8  — the admission ↔ table agreement (`completeness_problems`): `min` admitted with no cell;
//!   * the table ⇒ lowering agreement: EVERY exact cell compiles ADMITTED under its own result
//!     annotation into a module that validates (no admitted cell without a lowering, the C.25
//!     class), and every Refuse cell is refused;
//!   * NC36 (a)/(b)/(c) — the D5p sequence (`pow_specials.json`, every non-tie row, bitwise);
//!   * C.19 — channel R `complex-result` traps with `__refuse == 1` (never a value, never E);
//!   * the D5b guards (`MATH_GUARDS_OFF`): the host NaN / inf values come back;
//!   * C.11 (`INT_POW_ZERO_BASE_OVF`): `0 ** -1` takes channel O instead of ZeroDivisionError;
//!   * NC48 (`IDIV_NO_EXACT_TEST`): `(2**53+1) / 3` returns the double-rounded value, no channel O;
//!   * NC28 (`NC28_TABLE_OVERRIDE`): `2 + 3` refuses through R and `3 / 2` takes channel O;
//!   * NC35 (`NC35_OVERRIDE`): the emitted table differs from the committed table text;
//!   * NC42 (a) (`UNBOUND_MATH_ADMITTED`): an unbound bare math name is admitted by HIR and has no
//!     lowering (the admitted ⇒ lowered side of D10); (b) builtin `pow` lowered as `math.pow`.

use crate::codegen_wasm;
use crate::emit::numrepr_cells::{
    IDIV_NO_EXACT_TEST, INT_POW_ZERO_BASE_OVF, MATH_GUARDS_OFF, NC28_TABLE_OVERRIDE,
    POW_NAN_STEP_DROPPED, POW_NEG_OVF_DROPPED, POW_ZERO_BASE_EARLY,
};
use crate::numrepr_table::{self as table, Entry, Lowering, Res, Sc};

// #565: the codes the GENERATED raises set (their table entries). `**` / `pow`: `float_pow`'s "zero to a negative
// power" and ERANGE `(34, ...)`, `complex_pow`'s "complex exponentiation" (a negative base, a fractional exponent);
// `math.pow`: `math_pow_impl`'s "math domain error" / "math range error"; `math.exp`: "math range error"; the other
// math functions' domain errors format the operand (`math_1`, value-dependent).
const ZDE: i32 = pyths_hir::GenRaise::ZeroNegPow.code();
const MATH_DOMAIN: i32 = pyths_hir::GenRaise::MathDomain.code();
const MATH_RANGE: i32 = pyths_hir::GenRaise::MathRange.code();
const POW_OVERFLOW: i32 = pyths_hir::GenRaise::FloatPowOverflow.code();
const CPOW_OVERFLOW: i32 = pyths_hir::GenRaise::ComplexPowOverflow.code();
const VALUE_ERROR: i32 = pyths_hir::GenRaise::MathValueDomain.code();

fn with_mutant<T>(
    m: &'static std::thread::LocalKey<std::cell::Cell<bool>>,
    f: impl FnOnce() -> T,
) -> T {
    m.with(|c| c.set(true));
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    m.with(|c| c.set(false));
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

/// ECMAScript `Number::exponentiate` (the glue's `Math.pow`, pip's `_jsmath.js_pow`): the special
/// rows that differ from C99 (`1 ** nan`, `(±1) ** ±inf` are NaN); libm `pow` otherwise.
fn js_pow(x: f64, y: f64) -> f64 {
    if y.is_nan() {
        return f64::NAN;
    }
    if y == 0.0 {
        return 1.0;
    }
    if x.is_nan() {
        return f64::NAN;
    }
    if x.abs() == 1.0 && y.is_infinite() {
        return f64::NAN;
    }
    x.powf(y)
}

/// The outcome of one call: a value (raw bits), an error code (channel E), the channel-O flag, or
/// a trap (with the `__refuse` reason, 0 = none).
#[derive(Debug, Clone, PartialEq)]
enum Out {
    F(u64),
    I(i64),
    Err(i32),
    Ovf,
    Trap(i32),
}

struct Kernel {
    store: wasmi::Store<()>,
    inst: wasmi::Instance,
}

impl Kernel {
    fn new(src: &str) -> (Kernel, Vec<String>) {
        let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
        assert!(
            !out.compiled_functions.is_empty(),
            "nothing admitted: {:?}",
            out.rejected_functions
        );
        let engine = wasmi::Engine::default();
        let module = wasmi::Module::new(&engine, &out.wasm[..]).expect("valid module");
        let mut store = wasmi::Store::new(&engine, ());
        let mut linker = <wasmi::Linker<()>>::new(&engine);
        type Unary = (&'static str, fn(f64) -> f64);
        let unary: [Unary; 14] = [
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
        ];
        // #534 C1-C3: a non-frozen module reaches its CORE-MATH routines through the UNSPLICED
        // placeholder imports `pythscribe:crm.cr_<f>` (the natives `sqrt` / `fabs` / `floor` / `ceil`
        // are inline instructions). These controls keep the guards #534-INDEPENDENT by linking the
        // placeholders to the SAME ECMAScript-semantics host values (a dropped guard still shows a
        // host's value, never the CR routine's own special-value handling); the spliced module's
        // VALUES are pinned by `crm_test.rs` and `test_numeric_repr_493_m3b_crm.py`.
        for (name, f) in unary {
            linker.func_wrap("math", name, move |x: f64| f(x)).unwrap();
            if crate::emit::math_lowering(name) == Some(crate::emit::MathLowering::Crm) {
                linker
                    .func_wrap("pythscribe:crm", &format!("cr_{name}"), move |x: f64| f(x))
                    .unwrap();
            }
        }
        let atan2 = |y: f64, x: f64| y.atan2(x);
        linker.func_wrap("math", "atan2", atan2).unwrap();
        linker
            .func_wrap("pythscribe:crm", "cr_atan2", atan2)
            .unwrap();
        linker.func_wrap("math", "pow", js_pow).unwrap();
        linker
            .func_wrap("pythscribe:crm", "cr_pow", js_pow)
            .unwrap();
        let inst = linker
            .instantiate(&mut store, &module)
            .expect("instantiate")
            .start(&mut store)
            .expect("start");
        (Kernel { store, inst }, out.compiled_functions)
    }

    fn global(&mut self, name: &str) -> i32 {
        match self.inst.get_global(&self.store, name) {
            Some(g) => match g.get(&self.store) {
                wasmi::Val::I32(v) => v,
                other => panic!("{name}: {other:?}"),
            },
            None => 0,
        }
    }

    fn call(&mut self, name: &str, args: &[wasmi::Val]) -> Out {
        for g in ["__err_code", "__ovf", "__refuse"] {
            if let Some(gl) = self.inst.get_global(&self.store, g) {
                gl.set(&mut self.store, wasmi::Val::I32(0)).unwrap();
            }
        }
        let f = self.inst.get_func(&self.store, name).expect("export");
        let n = f.ty(&self.store).results().len();
        let mut res = [wasmi::Val::I32(0)];
        if f.call(&mut self.store, args, &mut res[..n]).is_err() {
            return Out::Trap(self.global("__refuse"));
        }
        let err = self.global("__err_code");
        if err != 0 {
            return Out::Err(err);
        }
        if self.global("__ovf") != 0 {
            return Out::Ovf;
        }
        match res[0] {
            wasmi::Val::F64(v) => Out::F(f64::from(v).to_bits()),
            wasmi::Val::I64(v) => Out::I(v),
            wasmi::Val::I32(v) => Out::I(v as i64),
            ref other => panic!("{other:?}"),
        }
    }
}

fn f(v: f64) -> wasmi::Val {
    wasmi::Val::F64(v.into())
}
fn i(v: i64) -> wasmi::Val {
    wasmi::Val::I64(v)
}

// ------------------------------------------------------------------------------------------------
// NC8: the admission ↔ table agreement (C.16 / I.1)
// ------------------------------------------------------------------------------------------------

#[test]
fn nc8_admission_and_table_agree() {
    let builtins = pyths_hir::wasm_analysis::wasm_admitted_builtins();
    let math = pyths_hir::wasm_analysis::wasm_admitted_math();
    let clean = table::completeness_problems(&builtins, &math);
    assert!(clean.is_empty(), "{clean:#?}");
    // NC8: `min` admitted without a table cell → the completeness test fails.
    let mut mutant = builtins.clone();
    mutant.push(("min", (2, 2)));
    let red = table::completeness_problems(&mutant, &math);
    assert!(
        red.iter().any(|p| p.contains("`min`")),
        "NC8 mutant must go RED: {red:#?}"
    );
    // and a math name admitted with no token / cell
    let mut m2 = math.clone();
    m2.push(("hypot", 2));
    assert!(!table::completeness_problems(&builtins, &m2).is_empty());
}

// ------------------------------------------------------------------------------------------------
// The table ⇒ lowering agreement: every exact cell is ADMITTED and lowered; every Refuse refused.
// ------------------------------------------------------------------------------------------------

fn ann(s: Sc) -> &'static str {
    match s {
        Sc::Bool => "bool",
        Sc::Int => "int",
        Sc::Float => "float",
    }
}

fn py_op(op: &str) -> Option<&'static str> {
    Some(match op {
        "add" => "+",
        "sub" => "-",
        "mul" => "*",
        "truediv" => "/",
        "floordiv" => "//",
        "mod" => "%",
        "pow" => "**",
        "lshift" => "<<",
        "rshift" => ">>",
        "and" => "&",
        "or" => "|",
        "xor" => "^",
        "matmul" => "@",
        "eq" => "==",
        "ne" => "!=",
        "lt" => "<",
        "le" => "<=",
        "gt" => ">",
        "ge" => ">=",
        "land" => "and",
        "lor" => "or",
        _ => return None,
    })
}

/// The witness function of one table key (`None`: the key has no expression spelling here — a
/// `for` iterable, a C.16 builtin with no admitted spelling, a Mixed `and`/`or`).
fn witness(e: &Entry) -> Option<(String, Option<Sc>)> {
    let ops = e.operands();
    let params: Vec<String> = ops
        .iter()
        .enumerate()
        .map(|(k, s)| format!("{}: {}", ["a", "b", "c"][k], ann(*s)))
        .collect();
    let names: Vec<&str> = ["a", "b", "c"][..ops.len()].to_vec();
    let op = e.op();
    let expr = if let Some(sym) = py_op(op) {
        format!("{} {sym} {}", names[0], names[1])
    } else {
        match op {
            "neg" => "-a".into(),
            "pos" => "+a".into(),
            "invert" => "~a".into(),
            "not" => "not a".into(),
            "range" => return None,
            m if m.starts_with("math.") => format!("{m}({})", names.join(", ")),
            b => format!("{b}({})", names.join(", ")),
        }
    };
    let result = match e {
        Entry::Cell(c) => match c.result {
            Res::Sc(s) => Some(s),
            Res::Mixed | Res::Iter => return None,
        },
        Entry::Refuse { .. } => None,
    };
    let ret = result.map_or("float", ann);
    Some((
        format!(
            "import math\ndef f({}) -> {ret}:\n    return {expr}\n",
            params.join(", ")
        ),
        result,
    ))
}

#[test]
fn every_exact_cell_is_admitted_and_lowered_every_refuse_cell_refused() {
    let mut bad = Vec::new();
    let mut checked = 0;
    for e in table::entries() {
        let Some((src, result)) = witness(e) else {
            continue;
        };
        let out = codegen_wasm(&pyths_parser::parse(&src).unwrap());
        let admitted = out.compiled_functions.iter().any(|n| n == "f");
        checked += 1;
        match (e, result) {
            (Entry::Cell(c), Some(_)) => {
                // C.16 builtins have Refuse entries; an admitted exact cell must lower and validate.
                if !admitted {
                    bad.push(format!(
                        "{}: exact cell not admitted: {:?}",
                        c.id, out.rejected_functions
                    ));
                } else if wasmparser::validate(&out.wasm).is_err() {
                    bad.push(format!("{}: admitted but the module is invalid", c.id));
                }
            }
            (Entry::Refuse { id, .. }, _) => {
                if admitted {
                    bad.push(format!("{id}: Refuse cell ADMITTED"));
                }
            }
            _ => {}
        }
    }
    assert!(checked > 250, "the witness set shrank: {checked}");
    assert!(bad.is_empty(), "{} disagreements: {bad:#?}", bad.len());
}

// ------------------------------------------------------------------------------------------------
// D5p (C.23 / C.19 / the `**` overflow sub-row): every non-tie row of `pow_specials.json`.
// ------------------------------------------------------------------------------------------------

// relfix2 (RCA M1c): the witness lives in tests/pythscribe/ (shipped test data). Under specs/ the public scrub
// deleted it, so `cargo test --workspace` did not compile in the scrubbed snapshot (release.sh Phase 6).
const POW_SPECIALS: &str = include_str!("../../../tests/pythscribe/pow_specials.json");

const POW_MODULE: &str = "import math\n\
def powf(x: float, y: float) -> float:\n    return x ** y\n\n\
def mpow(x: float, y: float) -> float:\n    return math.pow(x, y)\n\n\
def bpow(x: float, y: float) -> float:\n    return pow(x, y)\n\n\
def pif(x: int, y: float) -> float:\n    return x ** y\n\n\
def pbf(x: bool, y: float) -> float:\n    return x ** y\n\n\
def pfi(x: float, y: int) -> float:\n    return x ** y\n\n\
def pfb(x: float, y: bool) -> float:\n    return x ** y\n\n\
def mpif(x: int, y: float) -> float:\n    return math.pow(x, y)\n";

/// A fixture operand: its repr and WASM value (`True`/`False` → Bool, an int literal → Int).
fn operand(s: &str) -> (char, wasmi::Val) {
    match s {
        "True" => ('B', wasmi::Val::I32(1)),
        "False" => ('B', wasmi::Val::I32(0)),
        _ => match s.parse::<i64>() {
            Ok(n) => ('I', i(n)),
            Err(_) => ('F', f(parse_f(s))),
        },
    }
}

fn parse_f(s: &str) -> f64 {
    match s {
        "inf" => f64::INFINITY,
        "-inf" => f64::NEG_INFINITY,
        "nan" => f64::NAN,
        other => other.parse().unwrap(),
    }
}

/// The expected outcome of a fixture row (A-M3b: the guards decide the special rows; a finite
/// VALUE row takes the host value, so only non-tie rows are pinned bitwise).
/// #565: the generated-raise entry follows the CPython function that decides it: `math.pow` (`mpow`, `mpif`) vs
/// the `**` operator / builtin `pow`, whose overflow is `complex_pow`'s for a negative base and a fractional exponent.
fn expect(cpython: &str, name: &str, x: &wasmi::Val, y: &wasmi::Val) -> Out {
    let math = name.starts_with("mp");
    let as_f = |v: &wasmi::Val| match v {
        wasmi::Val::F64(b) => f64::from(*b),
        wasmi::Val::I64(n) => *n as f64,
        wasmi::Val::I32(n) => *n as f64,
        _ => f64::NAN,
    };
    let complex = as_f(x) < 0.0 && as_f(y).fract() != 0.0;
    match cpython {
        "ZeroDivisionError" => Out::Err(ZDE),
        "ValueError" => Out::Err(MATH_DOMAIN),
        "OverflowError" if math => Out::Err(MATH_RANGE),
        "OverflowError" if complex => Out::Err(CPOW_OVERFLOW),
        "OverflowError" => Out::Err(POW_OVERFLOW),
        "complex" => Out::Trap(1),
        v => Out::F(parse_f(v).to_bits()),
    }
}

fn same(got: &Out, want: &Out) -> bool {
    match (got, want) {
        (Out::F(a), Out::F(b)) => {
            let (x, y) = (f64::from_bits(*a), f64::from_bits(*b));
            (x.is_nan() && y.is_nan()) || a == b
        }
        _ => got == want,
    }
}

fn pow_mismatches(k: &mut Kernel) -> Vec<String> {
    let v: serde_json::Value = serde_json::from_str(POW_SPECIALS).unwrap();
    let mut bad = Vec::new();
    for r in v["rows"].as_array().unwrap() {
        if r["tie"].as_bool().unwrap() {
            continue; // the CR value: A-M3c (#534 C4)
        }
        let (xs, ys) = (r["x"].as_str().unwrap(), r["y"].as_str().unwrap());
        let ((rx, x), (ry, y)) = (operand(xs), operand(ys));
        let fns: &[&str] = match (r["op"].as_str().unwrap(), rx, ry) {
            ("pow", 'F', 'F') => &["powf", "bpow"],
            ("pow", 'I', 'F') => &["pif"],
            ("pow", 'B', 'F') => &["pbf"],
            ("pow", 'F', 'I') => &["pfi"],
            ("pow", 'F', 'B') => &["pfb"],
            ("mpow", 'F', 'F') => &["mpow"],
            ("mpow", 'I', 'F') => &["mpif"],
            other => panic!("a fixture row form the module does not cover: {other:?}"),
        };
        for name in fns {
            let want = expect(r["cpython"].as_str().unwrap(), name, &x, &y);
            let got = k.call(name, &[x.clone(), y.clone()]);
            if !same(&got, &want) {
                bad.push(format!("{name}({xs}, {ys}): want {want:?}, got {got:?}"));
            }
        }
    }
    bad
}

#[test]
fn d5p_every_special_row_is_cpythons_and_nc36_goes_red() {
    let (mut k, admitted) = Kernel::new(POW_MODULE);
    assert_eq!(admitted.len(), 8, "{admitted:?}");
    let bad = pow_mismatches(&mut k);
    assert!(
        bad.is_empty(),
        "{} rows differ: {:#?}",
        bad.len(),
        &bad[..bad.len().min(12)]
    );
    // W35 headline rows
    assert_eq!(
        k.call("powf", &[f(1.0), f(f64::NAN)]),
        Out::F(1.0f64.to_bits())
    );
    assert_eq!(
        k.call("mpow", &[f(-1.0), f(f64::INFINITY)]),
        Out::F(1.0f64.to_bits())
    );
    assert_eq!(
        k.call("powf", &[f(0.0), f(f64::NEG_INFINITY)]),
        Out::F(f64::INFINITY.to_bits())
    );
    assert_eq!(k.call("powf", &[f(-0.0), f(-1.0)]), Out::Err(ZDE));
    assert_eq!(k.call("mpow", &[f(0.0), f(-1.0)]), Out::Err(MATH_DOMAIN));
    assert_eq!(
        k.call("powf", &[f(-1e308), f(1.5)]),
        Out::Err(CPOW_OVERFLOW)
    );
    assert_eq!(
        k.call("powf", &[f(-8.0), f(1.0 / 3.0)]),
        Out::Trap(1),
        "C.19: channel R"
    );
    assert_eq!(
        k.call("powf", &[f(-8.0), f(2.0)]),
        Out::F(64.0f64.to_bits())
    );
    // NC36 (a): step 2's `y is nan` dropped → `1.0 ** nan` is the host's nan.
    let (mut m, _) = with_mutant(&POW_NAN_STEP_DROPPED, || Kernel::new(POW_MODULE));
    let got = m.call("powf", &[f(1.0), f(f64::NAN)]);
    assert!(
        matches!(got, Out::F(b) if f64::from_bits(b).is_nan()),
        "NC36 (a): {got:?}"
    );
    assert!(!pow_mismatches(&mut m).is_empty());
    // NC36 (b): the zero-base test before step 3 → `0.0 ** -inf` raises.
    let (mut m, _) = with_mutant(&POW_ZERO_BASE_EARLY, || Kernel::new(POW_MODULE));
    assert_eq!(
        m.call("powf", &[f(0.0), f(f64::NEG_INFINITY)]),
        Out::Err(ZDE),
        "NC36 (b)"
    );
    // NC36 (c): no overflow test in the negative-base branch → `(-1e308) ** 1.5` refuses (R).
    let (mut m, _) = with_mutant(&POW_NEG_OVF_DROPPED, || Kernel::new(POW_MODULE));
    assert_eq!(
        m.call("powf", &[f(-1e308), f(1.5)]),
        Out::Trap(1),
        "NC36 (c)"
    );
}

#[test]
fn d5p_holds_for_every_repr_form() {
    // Int ** Float, Bool ** Float, Float ** Int, Float ** Bool share the ONE sequence (C.9b).
    let src = "def pif(x: int, y: float) -> float:\n    return x ** y\n\n\
def pbf(x: bool, y: float) -> float:\n    return x ** y\n\n\
def pfi(x: float, y: int) -> float:\n    return x ** y\n\n\
def pfb(x: float, y: bool) -> float:\n    return x ** y\n";
    let (mut k, admitted) = Kernel::new(src);
    assert_eq!(admitted.len(), 4, "{admitted:?}");
    let one = Out::F(1.0f64.to_bits());
    assert_eq!(k.call("pif", &[i(1), f(f64::NAN)]), one, "W35 powi(1, nan)");
    assert_eq!(
        k.call("pbf", &[wasmi::Val::I32(1), f(f64::NAN)]),
        one,
        "True ** nan"
    );
    assert_eq!(k.call("pif", &[i(0), f(-1.0)]), Out::Err(ZDE));
    assert_eq!(k.call("pif", &[i(-8), f(0.5)]), Out::Trap(1));
    assert_eq!(k.call("pfi", &[f(0.0), i(-1)]), Out::Err(ZDE));
    assert_eq!(k.call("pfi", &[f(2.0), i(1025)]), Out::Err(POW_OVERFLOW));
    assert_eq!(k.call("pfb", &[f(f64::NAN), wasmi::Val::I32(0)]), one);
}

// ------------------------------------------------------------------------------------------------
// C.11: the exact Int `**` cell
// ------------------------------------------------------------------------------------------------

#[test]
fn c11_zero_to_negative_raises_and_the_control_goes_red() {
    let src = "def p(a: int, b: int) -> int:\n    return a ** b\n\n\
def q(a: int, b: int) -> int:\n    return pow(a, b)\n";
    let (mut k, admitted) = Kernel::new(src);
    assert_eq!(admitted.len(), 2);
    for name in ["p", "q"] {
        assert_eq!(k.call(name, &[i(2), i(3)]), Out::I(8));
        assert_eq!(
            k.call(name, &[i(0), i(-1)]),
            Out::Err(ZDE),
            "{name}: 0 ** -1"
        );
        assert_eq!(k.call(name, &[i(2), i(-1)]), Out::Ovf, "{name}: oIntNegPow");
        assert_eq!(k.call(name, &[i(3), i(40)]), Out::Ovf, "{name}: oI64");
    }
    let (mut m, _) = with_mutant(&INT_POW_ZERO_BASE_OVF, || Kernel::new(src));
    assert_eq!(
        m.call("p", &[i(0), i(-1)]),
        Out::Ovf,
        "control: v0.2.9 channel O"
    );
}

// ------------------------------------------------------------------------------------------------
// D5b (C.10): the math guard table
// ------------------------------------------------------------------------------------------------

const MATH_MODULE: &str = "import math\n\
def sq(x: float) -> float:\n    return math.sqrt(x)\n\n\
def lg(x: float) -> float:\n    return math.log(x)\n\n\
def lg2(x: float) -> float:\n    return math.log2(x)\n\n\
def lg10(x: float) -> float:\n    return math.log10(x)\n\n\
def ex(x: float) -> float:\n    return math.exp(x)\n\n\
def sn(x: float) -> float:\n    return math.sin(x)\n\n\
def cs(x: float) -> float:\n    return math.cos(x)\n\n\
def tn(x: float) -> float:\n    return math.tan(x)\n\n\
def asn(x: float) -> float:\n    return math.asin(x)\n\n\
def acs(x: float) -> float:\n    return math.acos(x)\n\n\
def atn(x: float) -> float:\n    return math.atan(x)\n\n\
def fab(x: float) -> float:\n    return math.fabs(x)\n\n\
def sqi(x: int) -> float:\n    return math.sqrt(x)\n";

/// (function, argument, the CPython 3.14 class or `None` for a value) — the D5b domain/overflow
/// edges, each pinned against CPython by the pip SPOT twin (`test_numeric_repr_493_m3b.py`).
const D5B_ROWS: &[(&str, f64, Option<i32>)] = &[
    ("sq", -1.0, Some(VALUE_ERROR)),
    ("sq", f64::NEG_INFINITY, Some(VALUE_ERROR)),
    ("sq", -0.0, None),
    ("sq", f64::NAN, None),
    ("sq", f64::INFINITY, None),
    ("lg", 0.0, Some(VALUE_ERROR)),
    ("lg", -0.0, Some(VALUE_ERROR)),
    ("lg", -1.0, Some(VALUE_ERROR)),
    ("lg", f64::NEG_INFINITY, Some(VALUE_ERROR)),
    ("lg", f64::NAN, None),
    ("lg", f64::INFINITY, None),
    ("lg2", 0.0, Some(VALUE_ERROR)),
    ("lg10", -2.0, Some(VALUE_ERROR)),
    ("ex", 1000.0, Some(MATH_RANGE)),
    ("ex", 710.0, Some(MATH_RANGE)),
    ("ex", 709.0, None),
    ("ex", f64::INFINITY, None),
    ("ex", f64::NEG_INFINITY, None),
    ("ex", f64::NAN, None),
    ("sn", f64::INFINITY, Some(VALUE_ERROR)),
    ("cs", f64::NEG_INFINITY, Some(VALUE_ERROR)),
    ("tn", f64::INFINITY, Some(VALUE_ERROR)),
    ("sn", f64::NAN, None),
    ("asn", 1.5, Some(VALUE_ERROR)),
    ("acs", -1.5, Some(VALUE_ERROR)),
    ("asn", f64::INFINITY, Some(VALUE_ERROR)),
    ("asn", 1.0, None),
    ("acs", f64::NAN, None),
    ("atn", f64::INFINITY, None),
    ("fab", f64::NEG_INFINITY, None),
];

fn d5b_mismatches(k: &mut Kernel) -> Vec<String> {
    let mut bad = Vec::new();
    for (name, x, want) in D5B_ROWS {
        let got = k.call(name, &[f(*x)]);
        let ok = match want {
            Some(code) => got == Out::Err(*code),
            None => matches!(got, Out::F(_)),
        };
        if !ok {
            bad.push(format!("{name}({x}): want {want:?}, got {got:?}"));
        }
    }
    bad
}

#[test]
fn d5b_math_guards_raise_cpythons_class_and_the_control_goes_red() {
    let (mut k, admitted) = Kernel::new(MATH_MODULE);
    assert_eq!(admitted.len(), 13, "{admitted:?}");
    let bad = d5b_mismatches(&mut k);
    assert!(bad.is_empty(), "{bad:#?}");
    assert_eq!(
        k.call("sqi", &[i(-4)]),
        Out::Err(VALUE_ERROR),
        "C.9b: an Int argument"
    );
    let (mut m, _) = with_mutant(&MATH_GUARDS_OFF, || Kernel::new(MATH_MODULE));
    let red = d5b_mismatches(&mut m);
    assert!(
        red.len() >= 15,
        "the D5b control must go RED on every guarded row: {red:#?}"
    );
}

// ------------------------------------------------------------------------------------------------
// NC48 (TO-A2) / NC28: the C.4 exactness test and the runtime table override
// ------------------------------------------------------------------------------------------------

const IDIV: &str = "def d(a: int, b: int) -> float:\n    return a / b\n\n\
def s(a: int, b: int) -> int:\n    return a + b\n";

#[test]
fn nc48_c4_exact_conversion_test_is_load_bearing() {
    let (mut k, _) = Kernel::new(IDIV);
    let big = (1i64 << 53) + 1;
    assert_eq!(
        k.call("d", &[i(big), i(3)]),
        Out::Ovf,
        "oDiv2p53: channel O"
    );
    assert_eq!(
        k.call("d", &[i(1 << 60), i(1 << 3)]),
        Out::F(1.4411518807585587e17f64.to_bits()),
        "TO-A2: exactly-representable operands past 2^53 are the exact path"
    );
    let (mut m, _) = with_mutant(&IDIV_NO_EXACT_TEST, || Kernel::new(IDIV));
    let got = m.call("d", &[i(big), i(3)]);
    assert_ne!(
        got,
        Out::Ovf,
        "NC48: the mutant must take the inexact value path"
    );
    assert_ne!(
        got,
        Out::F(3002399751580331.0f64.to_bits()),
        "NC48: the double-rounded value is not CPython's"
    );
}

#[test]
fn nc28_runtime_table_override_goes_loud_on_in_domain_cells() {
    let (mut k, _) = Kernel::new(IDIV);
    assert_eq!(k.call("s", &[i(2), i(3)]), Out::I(5));
    assert_eq!(k.call("d", &[i(3), i(2)]), Out::F(1.5f64.to_bits()));
    let (mut m, _) = with_mutant(&NC28_TABLE_OVERRIDE, || Kernel::new(IDIV));
    assert_eq!(
        m.call("s", &[i(2), i(3)]),
        Out::Trap(1),
        "NC28: add(Int,Int) → R"
    );
    assert_eq!(
        m.call("d", &[i(3), i(2)]),
        Out::Ovf,
        "NC28: truediv(Int,Int) → O"
    );
}

// ------------------------------------------------------------------------------------------------
// NC35 + the committed generated files (drift = RED)
// ------------------------------------------------------------------------------------------------

const COMMITTED_TABLE: &str = include_str!("../../../verification/numrepr-table.txt");
const COMMITTED_LOUD: &str = include_str!("../../../tests/pythscribe/loud_rows.json");

fn lf(s: &str) -> String {
    s.replace("\r\n", "\n")
}

#[test]
fn committed_table_files_equal_the_table_and_nc35_goes_red() {
    assert_eq!(
        lf(COMMITTED_TABLE),
        table::table_text(),
        "regenerate verification/numrepr-table.txt"
    );
    assert_eq!(
        lf(COMMITTED_LOUD),
        table::loud_rows_json(),
        "regenerate tests/pythscribe/loud_rows.json"
    );
    let flipped = with_mutant(&table::NC35_OVERRIDE, table::table_text);
    assert_ne!(
        lf(COMMITTED_TABLE),
        flipped,
        "NC35: a flipped cell must change the table"
    );
    for id in table::NC35_FLIPPED {
        assert!(
            flipped
                .lines()
                .any(|l| l.starts_with(&format!("{id}\trefuse"))),
            "NC35: {id} flipped to refuse"
        );
    }
}

// ------------------------------------------------------------------------------------------------
// D10 / NC42: admission and lowering agree in BOTH directions
// ------------------------------------------------------------------------------------------------

/// Every `(callee, binder kind, arity)` row over float arguments: HIR-admitted ⇒ codegen admits
/// it into a valid module (no backstop / "type-lowering gap"); HIR-refused ⇒ not compiled.
/// `force_hir`: the NC42 (a) mutant — the pre-D10 admission (an UNBOUND bare math name accepted
/// through `WASM_MATH_FUNCTIONS`), simulated by forcing such a row ELIGIBLE past HIR.
fn admission_lowering_disagreements(force_hir: bool) -> Vec<String> {
    let names: Vec<&str> = pyths_hir::wasm_analysis::wasm_admitted_builtins()
        .into_iter()
        .map(|(n, _)| n)
        .chain(
            pyths_hir::wasm_analysis::wasm_admitted_math()
                .into_iter()
                .map(|(n, _)| n),
        )
        .filter(|n| *n != "range" && *n != "len")
        .collect();
    let mut bad = Vec::new();
    for name in names {
        for binder in ["none", "alias", "attr"] {
            for arity in 1..=2usize {
                let params: Vec<String> = (0..arity).map(|k| format!("x{k}: float")).collect();
                let args: Vec<String> = (0..arity).map(|k| format!("x{k}")).collect();
                let (head, callee) = match binder {
                    "none" => (String::new(), name.to_string()),
                    "alias" => (format!("from math import {name}\n"), name.to_string()),
                    _ => ("import math\n".to_string(), format!("math.{name}")),
                };
                let src = format!(
                    "{head}def f({}) -> float:\n    return float({callee}({}))\n",
                    params.join(", "),
                    args.join(", ")
                );
                let module = pyths_parser::parse(&src).unwrap();
                let mut analysis = pyths_hir::analyze_module(&module);
                if force_hir && binder == "none" && !analysis.eligible.contains_key("f") {
                    analysis = crate::err_propagation_controls::forced_analysis(&module, "f");
                }
                let hir_admits = analysis.eligible.contains_key("f");
                let out = crate::codegen_wasm_from(&module, analysis);
                let lowered = out.compiled_functions.iter().any(|n| n == "f");
                if hir_admits && !lowered {
                    let why = out
                        .rejected_functions
                        .iter()
                        .find(|(n, _)| n == "f")
                        .map(|(_, r)| r.clone())
                        .unwrap_or_default();
                    // A typed-phase A2/A3 refusal of a well-formed call is admission, not a gap:
                    // only the no-lowering refusals count.
                    if why.contains("B1 backstop")
                        || why.contains("type-lowering")
                        || why.contains("no table cell")
                    {
                        bad.push(format!(
                            "{binder} `{callee}`/{arity}: admitted, not lowered: {why}"
                        ));
                    }
                }
                if !hir_admits && lowered {
                    bad.push(format!(
                        "{binder} `{callee}`/{arity}: refused by HIR but lowered"
                    ));
                }
            }
        }
    }
    bad
}

#[test]
fn nc42_admission_and_lowering_agree_both_ways() {
    let clean = admission_lowering_disagreements(false);
    assert!(clean.is_empty(), "{clean:#?}");
    // C.25b: an unbound bare `sqrt` is refused (CPython: NameError); a bound one is admitted.
    let unbound = pyths_hir::analyze_module(
        &pyths_parser::parse("def f(x: float) -> float:\n    return sqrt(x)\n").unwrap(),
    );
    assert!(!unbound.eligible.contains_key("f"));
    // NC42 (a): the unbound math name admitted again → admitted with no lowering → RED.
    let red = admission_lowering_disagreements(true);
    assert!(
        red.iter().any(|b| b.starts_with("none `sqrt`")),
        "NC42 (a) must go RED: {red:#?}"
    );
}

#[test]
fn d10_builtin_pow_is_the_power_cell_not_math_pow() {
    let src = "def bp(x: float, y: float) -> float:\n    return pow(x, y)\n\n\
def ip(a: int, b: int) -> int:\n    return pow(a, b)\n";
    let (mut k, admitted) = Kernel::new(src);
    assert_eq!(admitted.len(), 2);
    assert_eq!(
        k.call("ip", &[i(2), i(3)]),
        Out::I(8),
        "pow(2, 3) is the int 8"
    );
    assert_eq!(
        k.call("bp", &[f(0.0), f(-1.0)]),
        Out::Err(ZDE),
        "not math.pow's ValueError"
    );
    assert_eq!(
        k.call("bp", &[f(-8.0), f(1.0 / 3.0)]),
        Out::Trap(1),
        "complex-result (R)"
    );
    // `from math import pow` keeps the math.pow cell (ValueError).
    let (mut m, _) = Kernel::new(
        "from math import pow\ndef mp(x: float, y: float) -> float:\n    return pow(x, y)\n",
    );
    assert_eq!(m.call("mp", &[f(0.0), f(-1.0)]), Out::Err(MATH_DOMAIN));
    // the 3-argument form is refused (arity)
    let out = codegen_wasm(
        &pyths_parser::parse("def t(a: int, b: int, m: int) -> int:\n    return pow(a, b, m)\n")
            .unwrap(),
    );
    assert!(out.compiled_functions.is_empty());
    let _ = Lowering::FloatPow;
}

// ------------------------------------------------------------------------------------------------
// NC34: the Rust copy of the loud-predicate family is bound to the ONE committed witness fixture
// (the Python copy `tests/pythscribe/loud_pred.py` reads the same file).
// ------------------------------------------------------------------------------------------------

const LOUD_WITNESSES: &str = include_str!("../../../tests/pythscribe/loud_pred_witnesses.json");

fn pyval(v: &serde_json::Value) -> table::PyVal {
    let (k, x) = v.as_object().unwrap().iter().next().unwrap();
    match k.as_str() {
        "int" => {
            let s = x.as_str().unwrap();
            match s.parse::<i128>() {
                Ok(n) => table::PyVal::Int(n),
                Err(_) => table::PyVal::BigInt(if s.starts_with('-') { -1 } else { 1 }),
            }
        }
        "float" => table::PyVal::Float(x.as_str().unwrap().parse().unwrap()),
        "bool" => table::PyVal::Bool(x.as_bool().unwrap()),
        _ => table::PyVal::Complex,
    }
}

fn loud_fixture_mismatches(flip_first: bool) -> Vec<String> {
    let v: serde_json::Value = serde_json::from_str(LOUD_WITNESSES).unwrap();
    let mut bad = Vec::new();
    for (n, r) in v["rows"].as_array().unwrap().iter().enumerate() {
        let kind = table::LoudKind::ALL
            .into_iter()
            .find(|k| k.name() == r["kind"].as_str().unwrap())
            .expect("a LoudKind");
        let args: Vec<table::PyVal> = r["args"].as_array().unwrap().iter().map(pyval).collect();
        let o = &r["outcome"];
        let out = match o.get("ok") {
            Some(v) => table::PyOutcome::Value(pyval(v)),
            None => table::PyOutcome::Raised(o["err"].as_str().unwrap().to_string()),
        };
        let want = r["holds"].as_bool().unwrap() ^ (flip_first && n == 0);
        if table::loud_pred(kind, r["op"].as_str().unwrap(), &args, &out) != want {
            bad.push(format!("row {n}: {r}"));
        }
    }
    bad
}

#[test]
fn nc34_rust_loud_pred_is_bound_to_the_witness_fixture() {
    assert!(
        loud_fixture_mismatches(false).is_empty(),
        "{:#?}",
        loud_fixture_mismatches(false)
    );
    assert!(
        !loud_fixture_mismatches(true).is_empty(),
        "NC34 (b): a flipped fixture bit must go RED"
    );
}
