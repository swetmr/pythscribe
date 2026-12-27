//! #493a M3 paired controls (validation d′): the A3 division-family cells (C.4–C.7, #519) and the
//! D5c(iii) propagation gate (C.18 / C.22), driven in-crate through the shipped codegen and run
//! under wasmi. Each SPOT is paired with a `cfg(test)` mutant of `emit` that must turn it RED:
//!
//!   * NC-C5 (`DIV_ZERO_RAISE_OFF`): the zero-divisor raise dropped → `1.0 / 0.0` returns `inf`
//!     with no error code (the v0.2.9 #519 outcome);
//!   * NC6 (`FLOORDIV_NAIVE`): float `//` as `f64.floor(a / b)` → W17 `1.0 // 0.1` is `10.0`
//!     (CPython `9.0`), and the CPython bitwise table goes RED;
//!   * NC24 (`D5C_GATE_OFF`): since #515 the gate is the fallback for a function WITHOUT
//!     propagation (`ERR_PROPAGATION_OFF`); there, with the gate off, the C.22 (1) / C.18 (1)
//!     shapes, whose continuation would store the placeholder past the raise, are admitted again;
//!   * NC5 (`MIXED_CMP_NAIVE`): the Int/Float compare through `f64.convert_i64_s` → W14
//!     `2**53+1 == 2.0**53` is True and the CPython compare table goes RED;
//!   * `M3_CELLS_REFUSED`: the M1 behaviour (the Bool / floor / ceil delta cells refused) → the
//!     C.9/C.12/C.13 SPOTs are refused again.

use crate::codegen_wasm;
use crate::emit::numrepr::M3_CELLS_REFUSED;
use crate::emit::ERR_PROPAGATION_OFF;
use crate::emit::{
    CALL_BACKSTOP_OFF, FLOAT_TO_INT_TRUNC_SAT, FLOOR_CEIL_F64_ROUTE, IDIV_EXACT_WEAK,
    NEEDS_ERRORS_SCAN_DRIFT, NEG_SHIFT_OVF,
};
use crate::emit::{D5C_GATE_OFF, DIV_ZERO_RAISE_OFF, FLOORDIV_NAIVE, MIXED_CMP_NAIVE};
use crate::SETTLE_FIXPOINT_OFF;

const TABLE: &str = include_str!("../tests/fixtures/float_divmod_cpython.txt");
// #565: the codes the GENERATED raises set (their table entries): a Float-operand `/` `//` `%` zero divisor
// (`float_div` / `float_rem` / `_float_div_mod`) and an Int/Bool `/` one (`long_true_divide`)
const ZDE: i32 = pyths_hir::GenRaise::FloatDivZero.code();
const IZDE: i32 = pyths_hir::GenRaise::IntTrueDivZero.code();

fn with_mutant<T>(
    m: &'static std::thread::LocalKey<std::cell::Cell<bool>>,
    f: impl FnOnce() -> T,
) -> T {
    m.with(|c| c.set(true));
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    m.with(|c| c.set(false));
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

/// One compiled module, instantiated once, called many times (each call resets the status
/// globals first, as every host ladder does).
struct Kernel {
    store: wasmi::Store<()>,
    inst: wasmi::Instance,
}

impl Kernel {
    fn new(src: &str) -> Option<Kernel> {
        let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
        if out.compiled_functions.is_empty() {
            return None;
        }
        Some(Kernel::from_bytes(&out.wasm))
    }

    fn from_bytes(wasm: &[u8]) -> Kernel {
        let engine = wasmi::Engine::default();
        let module = wasmi::Module::new(&engine, wasm).expect("valid module");
        let mut store = wasmi::Store::new(&engine, ());
        let mut linker = <wasmi::Linker<()>>::new(&engine);
        // the host `math` imports a kernel may declare (floor/ceil are exact on every host)
        linker
            .func_wrap("math", "floor", |x: f64| x.floor())
            .unwrap();
        linker.func_wrap("math", "ceil", |x: f64| x.ceil()).unwrap();
        let inst = linker
            .instantiate(&mut store, &module)
            .expect("instantiate")
            .start(&mut store)
            .expect("start");
        Kernel { store, inst }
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

    fn reset(&mut self) {
        for name in ["__err_code", "__ovf"] {
            if let Some(g) = self.inst.get_global(&self.store, name) {
                g.set(&mut self.store, wasmi::Val::I32(0)).unwrap();
            }
        }
    }

    /// `(raw result, __err_code, __ovf)` of `name(args)` for any result type.
    fn call_raw(&mut self, name: &str, args: &[wasmi::Val]) -> (i64, i32, i32) {
        self.reset();
        let f = self.inst.get_func(&self.store, name).expect("export");
        let mut res = [wasmi::Val::I32(0)];
        f.call(&mut self.store, args, &mut res).expect("call");
        let v = match res[0] {
            wasmi::Val::I32(v) => v as i64,
            wasmi::Val::I64(v) => v,
            ref other => panic!("{other:?}"),
        };
        (v, self.global("__err_code"), self.global("__ovf"))
    }

    /// `Ok(__err_code)` of a void `name(args)`, or `Err(trap)` when the call traps.
    fn call_void(&mut self, name: &str, args: &[wasmi::Val]) -> Result<i32, String> {
        self.reset();
        let f = self.inst.get_func(&self.store, name).expect("export");
        f.call(&mut self.store, args, &mut [])
            .map_err(|e| e.to_string())?;
        Ok(self.global("__err_code"))
    }

    /// `(value, __err_code, __ovf)` of `name(args)` (f64 result).
    fn call_f64(&mut self, name: &str, args: &[wasmi::Val]) -> (f64, i32, i32) {
        self.reset();
        let f = self.inst.get_func(&self.store, name).expect("export");
        let mut res = [wasmi::Val::F64(0.0f64.into())];
        f.call(&mut self.store, args, &mut res).expect("call");
        let v = match res[0] {
            wasmi::Val::F64(v) => f64::from(v),
            ref other => panic!("{other:?}"),
        };
        (v, self.global("__err_code"), self.global("__ovf"))
    }
}

const FLOAT_OPS: &str = "def fdiv(a: float, b: float) -> float:\n    return a / b\n\n\
def ffloordiv(a: float, b: float) -> float:\n    return a // b\n\n\
def fmod_(a: float, b: float) -> float:\n    return a % b\n\n\
def faug(a: float, b: float) -> float:\n    a //= b\n    return a\n";

fn f(v: f64) -> wasmi::Val {
    wasmi::Val::F64(v.into())
}

/// The outcome of one cell call against one CPython table entry (`ZDE` or 16 hex digits).
fn matches(expect: &str, (v, err, ovf): (f64, i32, i32)) -> bool {
    if ovf != 0 {
        return false;
    }
    if expect == "ZDE" {
        return err == ZDE;
    }
    let want = f64::from_bits(u64::from_str_radix(expect, 16).unwrap());
    err == 0 && ((want.is_nan() && v.is_nan()) || want.to_bits() == v.to_bits())
}

/// Every CPython-table row whose WASM `//`, `%` or `/` outcome differs (bits or error class).
fn table_mismatches(k: &mut Kernel) -> Vec<String> {
    let mut bad = Vec::new();
    for line in TABLE
        .lines()
        .filter(|l| !l.starts_with('#') && !l.is_empty())
    {
        let p: Vec<&str> = line.split(' ').collect();
        let x = f64::from_bits(u64::from_str_radix(p[0], 16).unwrap());
        let y = f64::from_bits(u64::from_str_radix(p[1], 16).unwrap());
        for (name, want) in [("ffloordiv", p[2]), ("fmod_", p[3]), ("fdiv", p[4])] {
            let got = k.call_f64(name, &[f(x), f(y)]);
            if !matches(want, got) {
                bad.push(format!(
                    "{name}({x:e}, {y:e}): CPython {want}, WASM {got:?}"
                ));
            }
        }
        // the augmented form is the same cell
        let got = k.call_f64("faug", &[f(x), f(y)]);
        if !matches(p[2], got) {
            bad.push(format!(
                "faug({x:e}, {y:e}): CPython {}, WASM {got:?}",
                p[2]
            ));
        }
    }
    bad
}

/// C.5–C.7 (#519) + W17/W18: every float `//`, `%`, `/` (and `//=`) outcome on the CPython 3.14
/// table (the #519 witnesses, a special-value grid, 3000 pseudo-random pairs) is CPython's,
/// bitwise, including the ZeroDivisionError class (channel E code 5). NC6's mutant turns it RED.
#[test]
fn c6_c7_float_floordiv_mod_match_cpython_bitwise() {
    let mut k = Kernel::new(FLOAT_OPS).expect("admitted");
    let bad = table_mismatches(&mut k);
    assert!(
        bad.is_empty(),
        "{} mismatches, first: {:?}",
        bad.len(),
        &bad[..bad.len().min(8)]
    );
    // NC6: `f64.floor(a / b)` → W17 `1.0 // 0.1` = 10.0 (CPython 9.0) and the table goes RED.
    let mut m = with_mutant(&FLOORDIV_NAIVE, || Kernel::new(FLOAT_OPS)).expect("admitted");
    let (v, _, _) = m.call_f64("ffloordiv", &[f(1.0), f(0.1)]);
    assert_eq!(v, 10.0, "NC6 mutant: the naive algorithm");
    let (v, _, _) = k.call_f64("ffloordiv", &[f(1.0), f(0.1)]);
    assert_eq!(v, 9.0, "W17 clean: CPython's 9.0");
    assert!(
        !table_mismatches(&mut m).is_empty(),
        "NC6 must go RED on the CPython table"
    );
}

/// C.5 (#519): `0.0/0.0`, `1.0//0.0`, `1.0%0.0` (and `-0.0` divisors) raise ZeroDivisionError
/// (code 5) and return the sentinel; NC-C5 (the raise dropped) returns `inf`/`nan` with no code.
#[test]
fn nc_c5_zero_divisor_raises_through_channel_e() {
    let mut k = Kernel::new(FLOAT_OPS).expect("admitted");
    for (name, x, y) in [
        ("fdiv", 0.0, 0.0),
        ("fdiv", 1.0, -0.0),
        ("ffloordiv", 1.0, 0.0),
        ("fmod_", 1.0, 0.0),
        ("faug", 1.0, 0.0),
    ] {
        let (_, err, ovf) = k.call_f64(name, &[f(x), f(y)]);
        assert_eq!(
            (err, ovf),
            (ZDE, 0),
            "{name}({x}, {y}) must raise ZeroDivisionError"
        );
    }
    let mut m = with_mutant(&DIV_ZERO_RAISE_OFF, || Kernel::new(FLOAT_OPS)).expect("admitted");
    let (v, err, _) = m.call_f64("fdiv", &[f(1.0), f(0.0)]);
    assert!(
        err == 0 && v.is_infinite(),
        "NC-C5 must go RED: the mutant returns inf with no code, got {v} err={err}"
    );
}

/// C.4 (#519 `idiv(1, 0)`, #520): Int/Int `/` is exact when both operands are exactly
/// representable (every |x| <= 2^53), raises ZeroDivisionError on a zero divisor, and takes
/// channel O (`oDiv2p53`) otherwise — never the double-rounded value (`(2**53+1)/3`).
#[test]
fn c4_int_true_division_exact_zero_or_channel_o() {
    let src = "def idiv(a: int, b: int) -> float:\n    return a / b\n\n\
def bdiv(a: bool, b: bool) -> float:\n    return a / b\n";
    let mut k = Kernel::new(src).expect("admitted");
    let i = wasmi::Val::I64;
    assert_eq!(k.call_f64("idiv", &[i(7), i(2)]), (3.5, 0, 0));
    assert_eq!(k.call_f64("idiv", &[i(1), i(3)]), (1.0 / 3.0, 0, 0));
    let two53 = 1i64 << 53;
    assert_eq!(k.call_f64("idiv", &[i(two53), i(-two53)]), (-1.0, 0, 0));
    assert_eq!(k.call_f64("idiv", &[i(1), i(0)]).1, IZDE, "#519 idiv(1, 0)");
    assert_eq!(k.call_f64("idiv", &[i(0), i(0)]).1, IZDE);
    let (_, err, ovf) = k.call_f64("idiv", &[i(two53 + 1), i(3)]);
    assert_eq!(
        (err, ovf),
        (0, crate::abi::OVF_INT_TRUEDIV),
        "#520 (2**53+1)/3 goes to channel O, naming the int true division (I4)"
    );
    // S3 (the explicit paired control of this SPOT): the exactness test weakened to
    // `|v| < 2^63` (round-trip dropped) turns `(2**53+1)/3` into a silent rounded value.
    let mut weak = with_mutant(&IDIV_EXACT_WEAK, || Kernel::new(src)).expect("admitted");
    assert_eq!(
        weak.call_f64("idiv", &[i(two53 + 1), i(3)]).2,
        0,
        "IDIV_EXACT_WEAK must go RED: no channel O for (2**53+1)/3"
    );
    let (_, err, ovf) = k.call_f64("idiv", &[i(1), i(-two53 - 1)]);
    assert_eq!(
        (err, ovf),
        (0, crate::abi::OVF_INT_TRUEDIV),
        "a divisor past 2^53 goes to channel O"
    );
    // exactly representable operands past 2^53 stay exact (one correctly rounded division)
    assert_eq!(
        k.call_f64("idiv", &[i(i64::MIN), i(3)]),
        (-(2f64.powi(63)) / 3.0, 0, 0)
    );
    assert_eq!(k.call_f64("idiv", &[i(1 << 62), i(-1 << 60)]), (-4.0, 0, 0));
    let (_, err, ovf) = k.call_f64("idiv", &[i(i64::MAX), i(1)]);
    assert_eq!(
        (err, ovf),
        (0, crate::abi::OVF_INT_TRUEDIV),
        "i64::MAX is not an f64 (it would round to 2^63)"
    );
    let b = wasmi::Val::I32;
    assert_eq!(k.call_f64("bdiv", &[b(1), b(1)]), (1.0, 0, 0));
    assert_eq!(k.call_f64("bdiv", &[b(1), b(0)]).1, IZDE, "True / False");
}

fn admitted(src: &str) -> Vec<String> {
    let mut v = codegen_wasm(&pyths_parser::parse(src).unwrap()).compiled_functions;
    v.sort();
    v
}

fn reason(src: &str, name: &str) -> String {
    codegen_wasm(&pyths_parser::parse(src).unwrap())
        .rejected_functions
        .into_iter()
        .find(|(f, _)| f == name)
        .map(|(_, r)| r)
        .unwrap_or_default()
}

// C.22 (1) with a handler that does NOT catch ZeroDivisionError (the #496 rule refuses the
// ZeroDivisionError-handler shape already; this is the shape only the D5c(iii) gate sees).
const C22_1: &str = "def f(out: list[float], a: float) -> None:\n    try:\n        out[0] = 1.0 / a\n    except ValueError:\n        pass\n";
// C.18 (1): the callee arm.
const C18_1: &str = "def inv(a: float) -> float:\n    return 1.0 / a\n\n\
def f(xs: list[float], a: float) -> None:\n    r = inv(a)\n    xs[0] = r + 1.0\n";
// C.18 transitive (plan 4.4): f -> g -> h with the float `/` in h is caught at f.
const C18_3FN: &str = "def h(a: float) -> float:\n    return 1.0 / a\n\n\
def g(a: float) -> float:\n    return h(a)\n\n\
def f(xs: list[float], a: float) -> None:\n    r = g(a)\n    xs[0] = r\n";

/// NC24 / C.18 / C.22 under requirements D5c option (ii) (#515 / PLAN_445 root fix): a cell
/// inside a `try` body and a non-tail call into a (transitively) tagged function are ADMITTED,
/// because the function's lowering stops at the site / propagates after the call (the values
/// are pinned in `err_propagation_controls`). The D5c(iii) gate stays the FALLBACK for a function
/// that does not propagate: under `ERR_PROPAGATION_OFF` it refuses each shape again, and with the
/// gate off too (`D5C_GATE_OFF`) the shape is admitted without propagation (RED).
#[test]
fn nc24_d5c_propagation_gate_is_load_bearing() {
    for (src, refused, kept) in [
        (C22_1, "f", &[][..]),
        (C18_1, "f", &["inv"][..]),
        (C18_3FN, "f", &["g", "h"][..]),
    ] {
        let got = admitted(src);
        assert!(
            got.iter().any(|n| n == refused),
            "clean (option (ii)): `{refused}` admitted with propagation: {got:?}\n{src}"
        );
        for k in kept {
            assert!(
                got.iter().any(|n| n == k),
                "clean: `{k}` stays admitted: {got:?}\n{src}"
            );
        }
        let base = with_mutant(&ERR_PROPAGATION_OFF, || admitted(src));
        assert!(
            !base.iter().any(|n| n == refused),
            "fallback: without propagation `{refused}` is refused: {base:?}\n{src}"
        );
        let why = with_mutant(&ERR_PROPAGATION_OFF, || reason(src, refused));
        assert!(
            why.contains("[D5c(iii)"),
            "the reason names the gate: {why}"
        );
        let mutant = with_mutant(&ERR_PROPAGATION_OFF, || {
            with_mutant(&D5C_GATE_OFF, || admitted(src))
        });
        assert!(
            mutant.iter().any(|n| n == refused),
            "NC24 must go RED: with the gate off `{refused}` is admitted: {mutant:?}\n{src}"
        );
    }
    // a tail call is admitted (nothing of the caller runs after the callee's raise)
    let tail = "def inv(a: float) -> float:\n    return 1.0 / a\n\ndef f(a: float) -> float:\n    return inv(a)\n";
    assert_eq!(admitted(tail), vec!["f".to_string(), "inv".to_string()]);
    let mut k = Kernel::new(tail).expect("admitted");
    assert_eq!(
        k.call_f64("f", &[f(0.0)]).1,
        ZDE,
        "the raise propagates through the tail call"
    );
    assert_eq!(k.call_f64("f", &[f(4.0)]), (0.25, 0, 0));
}

const SCALAR_TABLE: &str = include_str!("../tests/fixtures/scalar_cells_cpython.txt");
const CMP_OPS: &str = "def eq(a: int, x: float) -> bool:\n    return a == x\n\n\
def lt(a: int, x: float) -> bool:\n    return a < x\n\n\
def le(a: int, x: float) -> bool:\n    return a <= x\n\n\
def gt(a: int, x: float) -> bool:\n    return a > x\n\n\
def ge(a: int, x: float) -> bool:\n    return a >= x\n\n\
def rgt(a: int, x: float) -> bool:\n    return x > a\n\n\
def chain(a: int, x: float) -> bool:\n    return a <= x < 2.0\n";
const INT_OPS: &str = "import math\n\ndef to_int(x: float) -> int:\n    return int(x)\n\n\
def fl(x: float) -> int:\n    return math.floor(x)\n\n\
def ce(x: float) -> int:\n    return math.ceil(x)\n";
// #565: `PyLong_FromDouble`'s two generated raises (NaN, +-inf) and the negative shift count
const VALUE_ERROR: i32 = pyths_hir::GenRaise::FloatNanToInt.code();
const OVERFLOW_ERROR: i32 = pyths_hir::GenRaise::FloatInfToInt.code();
const NEG_SHIFT: i32 = pyths_hir::GenRaise::NegativeShift.code();

fn cmp_mismatches(k: &mut Kernel) -> Vec<String> {
    let mut bad = Vec::new();
    for line in SCALAR_TABLE.lines().filter(|l| l.starts_with("cmp ")) {
        let p: Vec<&str> = line.split(' ').collect();
        let a: i64 = p[1].parse().unwrap();
        let x = f64::from_bits(u64::from_str_radix(p[2], 16).unwrap());
        let want: Vec<i32> = p[3..8].iter().map(|b| b.parse().unwrap()).collect();
        for (name, w) in ["eq", "lt", "le", "gt", "ge"].iter().zip(&want) {
            let got = k.call_raw(name, &[wasmi::Val::I64(a), f(x)]);
            if got != (*w as i64, 0, 0) {
                bad.push(format!("{a} {name} {x:e}: CPython {w}, WASM {got:?}"));
            }
        }
        // the mirrored operand order (`x > a` is `a < x`)
        let got = k.call_raw("rgt", &[wasmi::Val::I64(a), f(x)]);
        if got.0 != want[1] as i64 {
            bad.push(format!("{x:e} > {a}: CPython {}, WASM {got:?}", want[1]));
        }
    }
    bad
}

/// C.1/C.2 (#520 W14): every Int/Float comparison (both operand orders, and a chain link) is
/// CPython's exact comparison on the 3.14 table (a boundary grid + 1500 pseudo-random pairs).
/// NC5's mutant (the v0.2.9 `f64.convert_i64_s` path) turns W14 and the table RED.
#[test]
fn c1_c2_mixed_compare_is_exact() {
    let mut k = Kernel::new(CMP_OPS).expect("admitted");
    let bad = cmp_mismatches(&mut k);
    assert!(
        bad.is_empty(),
        "{} mismatches, first: {:?}",
        bad.len(),
        &bad[..bad.len().min(8)]
    );
    let w14 = [wasmi::Val::I64((1 << 53) + 1), f(2f64.powi(53))];
    assert_eq!(
        k.call_raw("eq", &w14).0,
        0,
        "W14: 2**53+1 == 2.0**53 is False"
    );
    assert_eq!(k.call_raw("chain", &[wasmi::Val::I64(1), f(1.0)]).0, 1);
    let mut m = with_mutant(&MIXED_CMP_NAIVE, || Kernel::new(CMP_OPS)).expect("admitted");
    assert_eq!(
        m.call_raw("eq", &w14).0,
        1,
        "NC5 mutant: the rounded compare"
    );
    assert!(
        !cmp_mismatches(&mut m).is_empty(),
        "NC5 must go RED on the CPython table"
    );
}

/// C.8/C.9 (#516, W20/W22): `int(x)`, `math.floor(x)`, `math.ceil(x)` are CPython's int, or
/// ValueError (nan), OverflowError (±inf), or channel O (a finite value outside i64), on the
/// 3.14 table; never the saturated / NaN→0 value of v0.2.9.
fn c89_mismatches(k: &mut Kernel) -> Vec<String> {
    let mut bad = Vec::new();
    for line in SCALAR_TABLE.lines().filter(|l| l.starts_with("int ")) {
        let p: Vec<&str> = line.split(' ').collect();
        let x = f64::from_bits(u64::from_str_radix(p[1], 16).unwrap());
        for (name, want) in [("to_int", p[2]), ("fl", p[3]), ("ce", p[4])] {
            let (v, err, ovf) = k.call_raw(name, &[f(x)]);
            let ok = match want {
                "ValueError" => err == VALUE_ERROR,
                "OverflowError" => err == OVERFLOW_ERROR,
                "OVF" => err == 0 && ovf == 1,
                n => err == 0 && ovf == 0 && v == n.parse::<i64>().unwrap(),
            };
            if !ok {
                bad.push(format!(
                    "{name}({x:e}): CPython {want}, WASM {:?}",
                    (v, err, ovf)
                ));
            }
        }
    }
    bad
}

#[test]
fn c8_c9_float_to_int_cells_match_cpython() {
    let mut k = Kernel::new(INT_OPS).expect("admitted");
    let bad = c89_mismatches(&mut k);
    assert!(
        bad.is_empty(),
        "{} mismatches, first: {:?}",
        bad.len(),
        &bad[..bad.len().min(8)]
    );
    // S2 (paired control): the v0.2.9 `i64.trunc_sat_f64_s` lowering goes RED on the table.
    let mut m = with_mutant(&FLOAT_TO_INT_TRUNC_SAT, || Kernel::new(INT_OPS)).expect("admitted");
    assert!(
        !c89_mismatches(&mut m).is_empty(),
        "FLOAT_TO_INT_TRUNC_SAT must go RED on the CPython C.8/C.9 table"
    );
}

/// Review B2 (C.9 keyed on the argument repr): `math.floor/ceil` of an Int is CPython's
/// `int.__floor__`, the identity; of a Bool, its int. Both spellings (`math.floor` and a bare
/// `from math import`) share the ONE lowering. CPython 3.14: `math.floor(2**53+1)` is
/// `9007199254740993`, `math.ceil(-(2**53)-1)` is `-9007199254740993`, `math.floor(True)` is
/// `1`. The paired mutant (`FLOOR_CEIL_F64_ROUTE`, the pre-fix f64 route) double-rounds.
const FLOOR_CEIL_INT: &str = "import math\nfrom math import floor, ceil\n\n\
def fi(a: int) -> int:\n    return math.floor(a)\n\n\
def ci(a: int) -> int:\n    return math.ceil(a)\n\n\
def bfi(a: int) -> int:\n    return floor(a)\n\n\
def bci(a: int) -> int:\n    return ceil(a)\n\n\
def fb(a: bool) -> int:\n    return math.floor(a)\n";

fn floor_ceil_int_mismatches(k: &mut Kernel) -> Vec<String> {
    use wasmi::Val::{I32, I64};
    let big = (1i64 << 53) + 1;
    let mut bad = Vec::new();
    for (name, arg, want) in [
        ("fi", I64(big), big),
        ("ci", I64(-big), -big),
        ("bfi", I64(big), big),
        ("bci", I64(-big), -big),
        ("fi", I64(i64::MAX), i64::MAX),
        ("ci", I64(i64::MIN), i64::MIN),
        ("fb", I32(1), 1),
        ("fb", I32(0), 0),
    ] {
        let got = k.call_raw(name, std::slice::from_ref(&arg));
        if got != (want, 0, 0) {
            bad.push(format!("{name}({arg:?}): CPython {want}, WASM {got:?}"));
        }
    }
    bad
}

#[test]
fn b2_floor_ceil_of_int_is_identity() {
    let mut k = Kernel::new(FLOOR_CEIL_INT).expect("admitted");
    assert_eq!(admitted_names(FLOOR_CEIL_INT).len(), 5);
    let bad = floor_ceil_int_mismatches(&mut k);
    assert!(bad.is_empty(), "{bad:?}");
    let mut m =
        with_mutant(&FLOOR_CEIL_F64_ROUTE, || Kernel::new(FLOOR_CEIL_INT)).expect("admitted");
    assert!(
        !floor_ceil_int_mismatches(&mut m).is_empty(),
        "FLOOR_CEIL_F64_ROUTE must go RED (math.floor(2**53+1) double-rounds)"
    );
}

/// Review B1: a caller of a function refused in the codegen typed phase must never lower to a
/// WASM no-op. The review's exact spelling (`def k(...) -> None: return f2(...)`) is already
/// refused by the `-> None`-returns-a-value rule; the REACHABLE spelling is a void call
/// STATEMENT `g(...)` into a callee refused for a non-raise reason (C.14 / C.3 / A2), which
/// D5c(iii) does not tag. CPython 3.14: `range(2.5)` and `xs[0.0]` raise TypeError. Root: after
/// every drain round the caller-demotion fixpoint demotes `k` (it runs on the JS/CPython path).
/// (Measured: before this fix the statement spelling was caught only by ACCIDENT, the call's
/// `drop` of an empty stack made the module invalid and the #364 fallback demoted `k`; nothing
/// structural kept an empty call out of a valid module.) Controls:
///   * `SETTLE_FIXPOINT_OFF` (the pre-fix drain): `k` is no longer demoted by the fixpoint (its
///     precise reason goes RED); only the backstop's refusal catches it;
///   * `CALL_BACKSTOP_OFF`, on an emitter handed an admitted set that calls a missing function
///     in a VALID-when-empty position (`return g(n)` in a `-> None` body): no refusal and the
///     call is a silent no-op (`k(2.5)` returns, no error), so the backstop assertions go RED.
const B1_SRC: &str = "def g(n: float) -> None:
    for i in range(n):
        pass

def k(n: float) -> None:
    g(n)
";
// the list twin (the review's C.14 shape, statement spelling)
const B1_C14: &str = "def g(xs: list[int], i: float) -> None:
    xs[0] = xs[i]

def k(xs: list[int], i: float) -> None:
    g(xs, i)
";
// the review's D5c shapes: `f2` refused by D5c(iii); `k` never admitted in either spelling
const B1_D5C_RET: &str = "def inv(a: float) -> float:
    return 1.0 / a

def f2(xs: list[float], a: float) -> None:
    r = inv(a)
    xs[0] = r

def k(xs: list[float], a: float) -> None:
    return f2(xs, a)
";
const B1_D5C_STMT: &str = "def inv(a: float) -> float:
    return 1.0 / a

def f2(xs: list[float], a: float) -> None:
    r = inv(a)
    xs[0] = r

def k(xs: list[float], a: float) -> None:
    f2(xs, a)
";

#[test]
fn b1_refused_callee_is_never_a_silent_no_op() {
    // #515 (D5c option (ii)): `f2` propagates, so nothing is refused; the review's shape (a
    // caller of a D5c-refused callee) is the fallback world, `ERR_PROPAGATION_OFF`.
    for src in [B1_D5C_RET, B1_D5C_STMT] {
        // clean: no D5c refusal anywhere. (`k` is refused for its own pre-existing reasons: the
        // `return f2(...)` spelling in a `-> None` body; the statement spelling's void-call `drop`
        // fails validation and the #364 fallback demotes by leave-one-out. Neither is D5c.)
        for name in ["f2", "k"] {
            let why = reason(src, name);
            assert!(!why.contains("D5c"), "{name}: {why}");
        }
        if src == B1_D5C_RET {
            assert!(admitted_names(src).contains(&"f2".to_string()), "{src}");
        }
        let why = with_mutant(&ERR_PROPAGATION_OFF, || reason(src, "f2"));
        assert!(
            why.contains("[D5c(iii)"),
            "the fallback gate refuses f2: {why}"
        );
        let got = with_mutant(&ERR_PROPAGATION_OFF, || admitted_names(src));
        assert!(!got.contains(&"k".to_string()), "{src}: {got:?}");
        assert!(!got.contains(&"f2".to_string()), "{src}: {got:?}");
    }
    for src in [B1_SRC, B1_C14] {
        let got = admitted_names(src);
        assert!(
            !got.contains(&"k".to_string()),
            "k must follow its refused callee to the JS path: {got:?}"
        );
        assert!(
            reason(src, "k").contains("which is not WASM-eligible"),
            "k is demoted by the call-consistency fixpoint: {:?}",
            reason(src, "k")
        );
    }
    // fixpoint mutant: k is no longer demoted by the fixpoint (RED on the fixpoint's reason);
    // the backstop still refuses it (never admitted, never silent)
    for src in [B1_SRC, B1_C14] {
        let why = with_mutant(&SETTLE_FIXPOINT_OFF, || reason(src, "k"));
        assert!(
            !why.contains("which is not WASM-eligible") && why.starts_with("[B1 backstop]"),
            "SETTLE_FIXPOINT_OFF must go RED on the fixpoint's demotion: {why:?}"
        );
        let got = with_mutant(&SETTLE_FIXPOINT_OFF, || admitted_names(src));
        assert!(!got.contains(&"k".to_string()), "{got:?}");
    }
    // The backstop as a unit (independent of admission): an inconsistent admitted set, `k`
    // admitted while its callee `g` is not, emitted directly.
    let src = "def g(n: float) -> None:
    for i in range(n):
        pass

def k(n: float) -> None:
    return g(n)
";
    let module = pyths_parser::parse(src).unwrap();
    let emit_without_g = || {
        let mut analysis = pyths_hir::analyze_module(&module);
        assert!(
            analysis.eligible.contains_key("k"),
            "k admitted by the analysis"
        );
        analysis.eligible.remove("g");
        crate::emit::WasmEmitter::emit_module_collecting(&module, &analysis)
    };
    let (bytes, refused) = emit_without_g();
    assert!(
        refused
            .iter()
            .any(|(n, r)| n == "k" && r.starts_with("[B1 backstop]")),
        "the backstop refuses k: {refused:?}"
    );
    let mut loud = Kernel::from_bytes(&bytes);
    assert!(
        loud.call_void("k", &[f(2.5)]).is_err(),
        "the backstop: a call to a function missing from the module traps"
    );
    let (bytes, refused) = with_mutant(&CALL_BACKSTOP_OFF, emit_without_g);
    assert!(
        !refused
            .iter()
            .any(|(n, r)| n == "k" && r.starts_with("[B1 backstop]")),
        "CALL_BACKSTOP_OFF: no backstop refusal"
    );
    let mut silent = Kernel::from_bytes(&bytes);
    assert_eq!(
        silent.call_void("k", &[f(2.5)]),
        Ok(0),
        "CALL_BACKSTOP_OFF must go RED: k(2.5) returns silently (CPython: TypeError)"
    );
}

/// Review S1: every emitted raise site is covered by `needs_errors` (the assert in
/// `emit_raise_code`). Paired control: a `needs_errors` scan that misses the C.8 cell
/// (`NEEDS_ERRORS_SCAN_DRIFT`) is a LOUD compile error, never a raise written into global 0.
#[test]
fn s1_needs_errors_covers_every_emitted_raise() {
    let src = "def to_int(x: float) -> int:\n    return int(x)\n";
    assert_eq!(admitted_names(src), vec!["to_int".to_string()]);
    let prev = std::panic::take_hook();
    std::panic::set_hook(Box::new(|_| {}));
    let drift =
        std::panic::catch_unwind(|| with_mutant(&NEEDS_ERRORS_SCAN_DRIFT, || admitted_names(src)));
    std::panic::set_hook(prev);
    assert!(
        drift.is_err(),
        "a drifted needs_errors scan must fail loudly at compile time: {drift:?}"
    );
}

fn admitted_names(src: &str) -> Vec<String> {
    let mut v = codegen_wasm(&pyths_parser::parse(src).unwrap()).compiled_functions;
    v.sort();
    v
}

/// C.12/C.13 (W23/W24): `-b`, `+b`, `~b`, `abs(b)` of a Bool are CPython ints; `b & c`,
/// `b | c`, `b ^ c` are CPython bools. With `M3_CELLS_REFUSED` (the M1 behaviour) they are
/// refused again.
#[test]
fn c12_c13_bool_cells() {
    let src = "def neg(a: bool) -> int:\n    return -a\n\ndef pos(a: bool) -> int:\n    return +a\n\n\
def inv(a: bool) -> int:\n    return ~a\n\ndef ab(a: bool) -> int:\n    return abs(a)\n\n\
def band(a: bool, b: bool) -> bool:\n    return a & b\n\ndef bor(a: bool, b: bool) -> bool:\n    return a | b\n\n\
def bxor(a: bool, b: bool) -> bool:\n    return a ^ b\n";
    let mut k = Kernel::new(src).expect("admitted");
    use wasmi::Val::I32;
    let (t, fl) = (I32(1), I32(0));
    for (name, args, want) in [
        ("neg", vec![t.clone()], -1),
        ("neg", vec![fl.clone()], 0),
        ("pos", vec![t.clone()], 1),
        ("inv", vec![t.clone()], -2),
        ("inv", vec![fl.clone()], -1),
        ("ab", vec![t.clone()], 1),
        ("band", vec![t.clone(), t.clone()], 1),
        ("band", vec![t.clone(), fl.clone()], 0),
        ("bor", vec![fl.clone(), t.clone()], 1),
        ("bxor", vec![t.clone(), t.clone()], 0),
    ] {
        assert_eq!(
            k.call_raw(name, &args),
            (want as i64, 0, 0),
            "{name}{args:?}"
        );
    }
    let names = admitted_names(src);
    assert_eq!(names.len(), 7, "all admitted: {names:?}");
    let refused = with_mutant(&M3_CELLS_REFUSED, || admitted_names(src));
    assert!(
        refused.is_empty(),
        "the M1 mutant refuses every delta cell again: {refused:?}"
    );
}

/// D5 (fable r3 S5): a negative shift count raises ValueError (channel E), never `__ovf`.
#[test]
fn negative_shift_raises_value_error() {
    let src = "def shl(a: int, b: int) -> int:\n    return a << b\n\ndef shr(a: int, b: int) -> int:\n    return a >> b\n";
    let mut k = Kernel::new(src).expect("admitted");
    use wasmi::Val::I64;
    assert_eq!(k.call_raw("shl", &[I64(1), I64(-1)]).1, NEG_SHIFT);
    assert_eq!(k.call_raw("shr", &[I64(1), I64(-1)]).1, NEG_SHIFT);
    assert_eq!(k.call_raw("shl", &[I64(1), I64(3)]), (8, 0, 0));
    assert_eq!(
        k.call_raw("shl", &[I64(1), I64(64)]).2,
        1,
        "channel O stays for a big <<"
    );
    // S2 (paired control): the pre-M3 `__ovf` outcome for a negative count goes RED.
    let mut m = with_mutant(&NEG_SHIFT_OVF, || Kernel::new(src)).expect("admitted");
    assert_ne!(
        m.call_raw("shl", &[I64(1), I64(-1)]).1,
        NEG_SHIFT,
        "NEG_SHIFT_OVF must go RED"
    );
}

/// C.3 / C.14 (W15, W25): no exact lowering, so Refuse: a list[int] vs list[float] compare, a
/// Float index, `range(<float>)`. Their Int/Int twins stay admitted (the refusal is not blanket).
#[test]
fn c3_c14_refuse_cells() {
    for (src, refused) in [
        ("def f(a: list[int], b: list[float]) -> bool:\n    return a == b\n", true),
        ("def f(a: list[int], b: list[int]) -> bool:\n    return a == b\n", false),
        ("def f(xs: list[int], i: float) -> int:\n    return xs[i]\n", true),
        ("def f(xs: list[int], i: int) -> int:\n    return xs[i]\n", false),
        ("def f(n: float) -> int:\n    s = 0\n    for i in range(n):\n        s += i\n    return s\n", true),
        ("def f(n: int) -> int:\n    s = 0\n    for i in range(n):\n        s += i\n    return s\n", false),
    ] {
        let got = admitted_names(src);
        assert_eq!(got.is_empty(), refused, "{src}: {got:?}");
        if refused {
            let why = codegen_wasm(&pyths_parser::parse(src).unwrap()).rejected_functions;
            assert!(!why.is_empty(), "{src}: a reason");
        }
    }
}
