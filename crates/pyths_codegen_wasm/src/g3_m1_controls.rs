//! G3 M1 (PLAN_wasm_gate_g3 §2 C7/C8/C9, §4 M1): SPOTs, a property run and the paired negative
//! controls for the `range` trip-count form (C7), the list-repeat count bound (C8) and the ONE
//! argument-aliasing scan text (C9). Every mutant here is a `cfg(test)` thread-local in `emit.rs`
//! (`review_mutant!`), flipped only in this file; each control asserts the mutant goes RED on
//! the witness that the fix makes GREEN.
//!
//! CPython values are spelled out (computed with `py -3.14`); the property run checks the WASM
//! lowering against a direct i128 transcription of CPython's `range()` (`compute_range_length`,
//! element `start + k*step`), over the STEP_LEN classes and random i64 near both ends.

use crate::abi::OVF_LIST_REPEAT;
use crate::bridge::{generate_bridge, ALIAS_SCAN_JS};
use crate::codegen_wasm;
use crate::emit::{
    LIST_REPEAT_MUL_BOUND, LIST_REPEAT_WRAP, RANGE_TRIPCOUNT_OFF, RANGE_ZERO_CHECK_OFF,
};
use crate::types::WasmType;
use crate::WasmExportInfo;
use std::collections::{BTreeMap, BTreeSet};

// #565: the code the GENERATED `range(.., 0)` raise sets (`validate_step`); a user `raise ValueError` would set the
// class code 1 instead. `INDEX_ERROR` is `stopv`'s USER `raise IndexError("stop")`: the class code.
const VALUE_ERROR: i32 = pyths_hir::GenRaise::RangeStepZero.code();
const INDEX_ERROR: i32 = 3;

fn with_mutant<T>(
    m: &'static std::thread::LocalKey<std::cell::Cell<bool>>,
    f: impl FnOnce() -> T,
) -> T {
    m.with(|c| c.set(true));
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    m.with(|c| c.set(false));
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

/// One call's outcome: the i64 result, `__err_code`, `__ovf`; `Err` on a trap or fuel exhaustion
/// (the watchdog verdict: a hang is RED, never a pass).
type Outcome = Result<(i64, i32, i32), String>;

struct Kernel {
    store: wasmi::Store<()>,
    inst: wasmi::Instance,
}

impl Kernel {
    fn new(src: &str, want: &[&str]) -> Kernel {
        let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
        for w in want {
            assert!(
                out.compiled_functions.iter().any(|c| c == w),
                "`{w}` must be admitted to WASM (got {:?}, rejected {:?})",
                out.compiled_functions,
                out.rejected_functions
            );
        }
        let mut cfg = wasmi::Config::default();
        cfg.consume_fuel(true);
        let engine = wasmi::Engine::new(&cfg);
        let module = wasmi::Module::new(&engine, &out.wasm[..]).expect("valid module");
        let mut store = wasmi::Store::new(&engine, ());
        let linker = <wasmi::Linker<()>>::new(&engine);
        store.set_fuel(u64::MAX).unwrap();
        let inst = linker
            .instantiate(&mut store, &module)
            .expect("instantiate")
            .start(&mut store)
            .expect("start");
        Kernel { store, inst }
    }

    fn global(&self, name: &str) -> i32 {
        match self
            .inst
            .get_global(&self.store, name)
            .map(|g| g.get(&self.store))
        {
            Some(wasmi::Val::I32(v)) => v,
            _ => 0,
        }
    }

    fn call(&mut self, name: &str, args: &[i64]) -> Outcome {
        for g in ["__err_code", "__ovf"] {
            if let Some(g) = self.inst.get_global(&self.store, g) {
                g.set(&mut self.store, wasmi::Val::I32(0)).unwrap();
            }
        }
        // the watchdog: 50M units is far above any legitimate witness here
        self.store.set_fuel(50_000_000).unwrap();
        let f = self.inst.get_func(&self.store, name).expect("export");
        let a: Vec<wasmi::Val> = args.iter().map(|v| wasmi::Val::I64(*v)).collect();
        let mut res = [wasmi::Val::I64(0)];
        f.call(&mut self.store, &a, &mut res)
            .map_err(|e| e.to_string())?;
        let v = match res[0] {
            wasmi::Val::I64(v) => v,
            wasmi::Val::I32(v) => v as i64,
            ref o => panic!("{o:?}"),
        };
        Ok((v, self.global("__err_code"), self.global("__ovf")))
    }
}

// ------------------------------------------------------------------------------------------ C7

/// count / last element / xor of the elements of `for i in range(a, b, s)` (variable step), and
/// the same three for the literal-step forms `7`, `-7`, `2`, `0`.
const RANGE_SRC: &str = "\
def rcount(a: int, b: int, s: int) -> int:\n    t = 0\n    for i in range(a, b, s):\n        t += 1\n    return t\n\n\
def rlast(a: int, b: int, s: int) -> int:\n    last = 7\n    for i in range(a, b, s):\n        last = i\n    return last\n\n\
def rxor(a: int, b: int, s: int) -> int:\n    x = 0\n    for i in range(a, b, s):\n        x = x ^ i\n    return x\n\n\
def rcount7(a: int, b: int) -> int:\n    t = 0\n    for i in range(a, b, 7):\n        t += 1\n    return t\n\n\
def rlast_m7(a: int, b: int) -> int:\n    last = 7\n    for i in range(a, b, -7):\n        last = i\n    return last\n\n\
def rzero(a: int, b: int) -> int:\n    t = 0\n    for i in range(a, b, 0):\n        t += 1\n    return t\n\n\
def stopv(a: int) -> int:\n    if a == 0:\n        raise IndexError(\"stop\")\n    return 9\n\n\
def rorder(a: int) -> int:\n    t = 0\n    for i in range(5, stopv(a), 0):\n        t += 1\n    return t\n\n\
def relse(a: int, b: int, s: int, k: int) -> int:\n    t = 0\n    for i in range(a, b, s):\n        if i == k:\n            break\n        t += 1\n    else:\n        t = t + 1000\n    return t\n";

const RANGE_FNS: &[&str] = &[
    "rcount", "rlast", "rxor", "rcount7", "rlast_m7", "rzero", "rorder", "relse", "stopv",
];

/// CPython `range(a, b, s)` over the exact integers: the elements (s != 0).
fn py_range(a: i64, b: i64, s: i64) -> impl Iterator<Item = i64> {
    let (a, b, s) = (a as i128, b as i128, s as i128);
    let n: i128 = if s > 0 && a < b {
        (b - a - 1) / s + 1
    } else if s < 0 && a > b {
        (a - b - 1) / (-s) + 1
    } else {
        0
    };
    (0..n).map(move |k| (a + k * s) as i64)
}

fn py_len(a: i64, b: i64, s: i64) -> i128 {
    let (a, b, s) = (a as i128, b as i128, s as i128);
    if s > 0 && a < b {
        (b - a - 1) / s + 1
    } else if s < 0 && a > b {
        (a - b - 1) / (-s) + 1
    } else {
        0
    }
}

/// The expected (count, last, xor) outcome of the three variable-step kernels.
fn expect_range(a: i64, b: i64, s: i64) -> [Outcome; 3] {
    if s == 0 {
        // CPython: ValueError("range() arg 3 must not be zero"); the WASM sentinel is 0
        return [
            Ok((0, VALUE_ERROR, 0)),
            Ok((0, VALUE_ERROR, 0)),
            Ok((0, VALUE_ERROR, 0)),
        ];
    }
    let (mut c, mut last, mut x) = (0i64, 7i64, 0i64);
    for v in py_range(a, b, s) {
        c += 1;
        last = v;
        x ^= v;
    }
    [Ok((c, 0, 0)), Ok((last, 0, 0)), Ok((x, 0, 0))]
}

fn range_kernel() -> Kernel {
    Kernel::new(RANGE_SRC, RANGE_FNS)
}

fn run3(k: &mut Kernel, a: i64, b: i64, s: i64) -> [Outcome; 3] {
    [
        k.call("rcount", &[a, b, s]),
        k.call("rlast", &[a, b, s]),
        k.call("rxor", &[a, b, s]),
    ]
}

const MAX: i64 = i64::MAX;
const MIN: i64 = i64::MIN;

/// The C7 SPOTs (CPython values by hand, checked with `py -3.14`).
#[test]
fn c7_spots_range_step() {
    let mut k = range_kernel();
    // step 0 -> ValueError, every sign of start, within the watchdog
    for a in [5, 0, -5] {
        assert_eq!(
            k.call("rcount", &[a, 0, 0]),
            Ok((0, VALUE_ERROR, 0)),
            "range({a}, 0, 0)"
        );
        assert_eq!(
            k.call("rzero", &[a, 10]),
            Ok((0, VALUE_ERROR, 0)),
            "literal step 0, start {a}"
        );
    }
    // the operands are evaluated BEFORE the step-0 check: `range(5, stopv(a), 0)` with a == 0 is
    // CPython's IndexError (raised by the stop operand), with a == 1 its ValueError
    assert_eq!(k.call("rorder", &[0]), Ok((0, INDEX_ERROR, 0)));
    assert_eq!(k.call("rorder", &[1]), Ok((0, VALUE_ERROR, 0)));
    // near i64::MAX: range(2**63-10, 2**63-1, 5) -> [2**63-10, 2**63-5]
    assert_eq!(k.call("rcount", &[MAX - 9, MAX, 5]), Ok((2, 0, 0)));
    assert_eq!(k.call("rlast", &[MAX - 9, MAX, 5]), Ok((MAX - 4, 0, 0)));
    // the full-span witnesses (fable r2 build obligation 4): range(-2**63, 2**63-1, 2**62) has
    // 4 elements, last 2**62; range(2**63-1, -2**63, -2**63) has 2, last -1
    assert_eq!(
        run3(&mut k, MIN, MAX, 1 << 62),
        expect_range(MIN, MAX, 1 << 62)
    );
    assert_eq!(k.call("rlast", &[MIN, MAX, 1 << 62]), Ok((1 << 62, 0, 0)));
    assert_eq!(run3(&mut k, MAX, MIN, MIN), expect_range(MAX, MIN, MIN));
    assert_eq!(k.call("rlast", &[MAX, MIN, MIN]), Ok((-1, 0, 0)));
    // wrap witness for a constant step: range(2**63-10, 2**63-1, 7) -> [2**63-10, 2**63-3]
    assert_eq!(k.call("rcount7", &[MAX - 9, MAX]), Ok((2, 0, 0)));
    assert_eq!(k.call("rlast_m7", &[MIN + 9, MIN]), Ok((MIN + 2, 0, 0)));
    // empty ranges leave the target unbound-by-the-loop (CPython: unchanged)
    assert_eq!(k.call("rlast", &[5, 5, 3]), Ok((7, 0, 0)));
    assert_eq!(k.call("rlast", &[5, 9, -3]), Ok((7, 0, 0)));
    // for/else + break on the trip-count form
    assert_eq!(k.call("relse", &[0, 10, 3, 6]), Ok((2, 0, 0))); // 0, 3, then break at 6
    assert_eq!(k.call("relse", &[0, 10, 3, 5]), Ok((1004, 0, 0))); // exhausted -> else
}

/// The C7 property run: (start, stop, step) over the STEP_LEN classes and random i64 near both
/// ends, count + last + xor (the latter two do not depend on `len(list(...))`).
#[test]
fn c7_pbt_range_against_cpython_model() {
    let mut k = range_kernel();
    let edges: [i64; 14] = [
        0,
        1,
        -1,
        2,
        -2,
        5,
        -5,
        1 << 62,
        -(1 << 62),
        MAX,
        MIN,
        MAX - 1,
        MIN + 1,
        1 << 32,
    ];
    let steps: [i64; 12] = [1, -1, 2, -2, 3, -3, 7, 1 << 62, -(1 << 62), MAX, MIN, 0];
    let mut cases = 0u32;
    for &a in &edges {
        for &b in &edges {
            for &s in &steps {
                if py_len(a, b, s) > 100_000 {
                    continue; // an unbounded trip count: the full-span SPOTs cover these edges
                }
                assert_eq!(
                    run3(&mut k, a, b, s),
                    expect_range(a, b, s),
                    "range({a}, {b}, {s})"
                );
                cases += 1;
            }
        }
    }
    // random near both ends + small random ranges (bounded trip counts)
    let mut x: u64 = 0x9E37_79B9_7F4A_7C15;
    let mut next = || {
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        x
    };
    for _ in 0..4000 {
        let r = next();
        let base = match r % 3 {
            0 => MAX - (next() % 4096) as i64,
            1 => MIN + (next() % 4096) as i64,
            _ => (next() % 8192) as i64 - 4096,
        };
        let a = base;
        let b = base.wrapping_add((next() % 8192) as i64 - 4096);
        let s = match next() % 4 {
            0 => ((next() % 64) as i64) - 32,
            1 => (next() >> 1) as i64, // huge positive
            2 => -((next() >> 1) as i64),
            _ => ((next() % 9) as i64) - 4,
        };
        if py_len(a, b, s) > 100_000 {
            continue;
        }
        assert_eq!(
            run3(&mut k, a, b, s),
            expect_range(a, b, s),
            "range({a}, {b}, {s})"
        );
        cases += 1;
    }
    assert!(cases >= 3000, "non-vacuity: {cases} cases");
}

/// Paired control (C7): the v0.2.9 bound-test loop for a non-`±1` step wraps past i64::MAX on
/// the full-span witness (a hang under the watchdog, or a wrong count) and hangs on step 0.
#[test]
fn c7_control_tripcount_off_goes_red() {
    with_mutant(&RANGE_TRIPCOUNT_OFF, || {
        let mut k = range_kernel();
        let span = k.call("rcount", &[MIN, MAX, 1 << 62]);
        assert_ne!(
            span,
            Ok((4, 0, 0)),
            "RANGE_TRIPCOUNT_OFF must go RED on the full span"
        );
        let zero = k.call("rcount", &[5, 0, 0]);
        assert_ne!(
            zero,
            Ok((0, VALUE_ERROR, 0)),
            "RANGE_TRIPCOUNT_OFF must go RED on step 0"
        );
        let wrap7 = k.call("rcount7", &[MAX - 9, MAX]);
        assert_ne!(
            wrap7,
            Ok((2, 0, 0)),
            "RANGE_TRIPCOUNT_OFF must go RED on the step-7 wrap"
        );
    });
}

/// Paired control (C7): the trip-count form WITHOUT the step-0 check traps (unsigned division
/// by zero) instead of raising ValueError.
#[test]
fn c7_control_zero_check_off_goes_red() {
    with_mutant(&RANGE_ZERO_CHECK_OFF, || {
        let mut k = range_kernel();
        assert_ne!(k.call("rcount", &[5, 0, 0]), Ok((0, VALUE_ERROR, 0)));
        assert_ne!(k.call("rzero", &[5, 10]), Ok((0, VALUE_ERROR, 0)));
    });
}

/// The `±1` and implicit-step loops are BYTE-IDENTICAL with and without the trip-count form
/// (the Livermore hot form is untouched): a module of only `±1` ranges compiles to the same
/// bytes under RANGE_TRIPCOUNT_OFF (the pre-G3 lowering for every step).
#[test]
fn c7_unit_step_bytes_unchanged() {
    let src = "def up(n: int) -> int:\n    t = 0\n    for i in range(n):\n        t += i\n    return t\n\n\
def up2(a: int, b: int) -> int:\n    t = 0\n    for i in range(a, b):\n        t += i\n    return t\n\n\
def up1(a: int, b: int) -> int:\n    t = 0\n    for i in range(a, b, 1):\n        t += i\n    return t\n\n\
def down(a: int, b: int) -> int:\n    t = 0\n    for i in range(a, b, -1):\n        t += i\n    return t\n";
    let head = codegen_wasm(&pyths_parser::parse(src).unwrap()).wasm;
    let pre = with_mutant(&RANGE_TRIPCOUNT_OFF, || {
        codegen_wasm(&pyths_parser::parse(src).unwrap()).wasm
    });
    assert_eq!(head, pre, "a `±1` range loop changed bytes");
    // non-vacuity: a non-unit step DOES change the bytes
    let src7 = src.replace("range(a, b, 1)", "range(a, b, 7)");
    let head7 = codegen_wasm(&pyths_parser::parse(&src7).unwrap()).wasm;
    let pre7 = with_mutant(&RANGE_TRIPCOUNT_OFF, || {
        codegen_wasm(&pyths_parser::parse(&src7).unwrap()).wasm
    });
    assert_ne!(head7, pre7);
}

/// S4 (flipped by #493b Mb1a): an array kernel takes the trip-count form for a non-`±1` step like
/// every other function (the frozen v0.2.9 layout exemption is gone), so `range(0, n, 2)` differs
/// from `range(0, n, 1)` by more than the step immediate (the `$for_tc_<v>` local + the form).
const ARRAY_STEP_SRC: &str = "def fstep(a: Array[float64], n: int) -> float:
    t = 0.0
    for i in range(0, n, STEP):
        t += a[i]
    return t
";

fn array_step_bytes(step: &str) -> Vec<u8> {
    let out = codegen_wasm(&pyths_parser::parse(&ARRAY_STEP_SRC.replace("STEP", step)).unwrap());
    assert!(
        out.compiled_functions.iter().any(|f| f == "fstep"),
        "fstep admitted: {:?}",
        out.rejected_functions
    );
    out.wasm
}

fn byte_diffs(a: &[u8], b: &[u8]) -> usize {
    if a.len() != b.len() {
        return usize::MAX;
    }
    a.iter().zip(b).filter(|(x, y)| x != y).count()
}

#[test]
fn c7_array_kernel_step_takes_the_tripcount_form() {
    let one = array_step_bytes("1");
    assert!(
        byte_diffs(&one, &array_step_bytes("2")) > 1,
        "an array kernel's non-unit step takes the trip-count form (not the frozen layout)"
    );
}

// ------------------------------------------------------------------------------------------ C8

/// `len(xs * n)` for xs = [] / [x] / [x, x, x, x] (float elements) and `[x] * n` int elements.
const REPEAT_SRC: &str = "\
def rep0(n: int) -> int:\n    xs = [1.5] * 0\n    return len(xs * n)\n\n\
def rep1(n: int) -> int:\n    xs = [1.5]\n    return len(xs * n)\n\n\
def rep4(n: int) -> int:\n    xs = [1.5, 2.5, 3.5, 4.5]\n    return len(xs * n)\n\n\
def rep1i(n: int) -> int:\n    return len([7] * n)\n\n\
def repsum(n: int) -> int:\n    xs = [1, 2] * n\n    t = 0\n    for v in xs:\n        t += v\n    return t\n";

const REPEAT_FNS: &[&str] = &["rep0", "rep1", "rep4", "rep1i", "repsum"];

/// CPython's outcome of `len(xs * n)` with `len(xs) == l`: `Some(len)` or `None` = the
/// MemoryError domain (the WASM lowering flags channel O: the exact arm answers).
fn py_repeat_len(l: i64, n: i64) -> Option<i64> {
    if l == 0 || n <= 0 {
        return Some(0);
    }
    let total = (l as i128) * (n as i128);
    // CPython's PY_SSIZE_T_MAX / n division bound; anything past ~2**28 elements is beyond the
    // WASM i32 heap and is answered by the exact arm (`__ovf`)
    if total > (1i128 << 28) {
        None
    } else {
        Some(total as i64)
    }
}

#[test]
fn c8_spots_list_repeat_count() {
    let mut k = Kernel::new(REPEAT_SRC, REPEAT_FNS);
    let counts: [i64; 9] = [0, 1, -3, 3, (1 << 53) + 1, (1 << 62) + 1, MAX, MIN, 1 << 31];
    for &n in &counts {
        for (f, l) in [("rep0", 0i64), ("rep1", 1), ("rep4", 4), ("rep1i", 1)] {
            let got = k.call(f, &[n]);
            match py_repeat_len(l, n) {
                Some(want) => assert_eq!(got, Ok((want, 0, 0)), "{f}({n})"),
                // out of range: channel O, never a wrapped length
                None => assert_eq!(
                    got.map(|(_, e, o)| (e, o)),
                    Ok((0, OVF_LIST_REPEAT)),
                    "{f}({n})"
                ),
            }
        }
    }
    assert_eq!(k.call("repsum", &[3]), Ok((9, 0, 0)));
    assert_eq!(k.call("repsum", &[-1]), Ok((0, 0, 0)));
    // the B4 witness: [x, x, x, x] * (2**62 + 1) -- an unchecked i64 product wraps to 4
    assert_eq!(
        k.call("rep4", &[(1 << 62) + 1]).map(|(_, _, o)| o),
        Ok(OVF_LIST_REPEAT)
    );
}

/// Paired control (C8): the v0.2.9 `i32.wrap_i64` narrowing returns a length-1 list for
/// `[x] * (2**53 + 1)` (CPython: MemoryError), silently.
#[test]
fn c8_control_wrap_goes_red() {
    with_mutant(&LIST_REPEAT_WRAP, || {
        let mut k = Kernel::new(REPEAT_SRC, REPEAT_FNS);
        assert_eq!(
            k.call("rep1", &[(1 << 53) + 1]),
            Ok((1, 0, 0)),
            "the v0.2.9 silent length 1"
        );
    });
}

/// Paired control (C8): a size bound tested on the WRAPPING `len * n` product passes the B4
/// witness: `[x, x, x, x] * (2**62 + 1)` -> 4 * (2**62 + 1) wraps to 4 -> a silent 4-list.
#[test]
fn c8_control_mul_bound_goes_red() {
    with_mutant(&LIST_REPEAT_MUL_BOUND, || {
        let mut k = Kernel::new(REPEAT_SRC, REPEAT_FNS);
        assert_eq!(
            k.call("rep4", &[(1 << 62) + 1]),
            Ok((4, 0, 0)),
            "the wrapped silent 4-list"
        );
    });
}

// ------------------------------------------------------------------------------------------ C9

fn export(name: &str, params: &[WasmType], array_kernel: bool) -> WasmExportInfo {
    WasmExportInfo {
        mutates: Vec::new(),
        name: name.into(),
        params: params
            .iter()
            .enumerate()
            .map(|(i, t)| (format!("p{i}"), t.clone()))
            .collect(),
        return_type: Some(WasmType::F64),
        pos_only: 0,
        array_kernel,
    }
}

fn glue(exports: &[WasmExportInfo]) -> String {
    generate_bridge(
        "m.wasm",
        exports,
        &BTreeSet::new(),
        true,
        false,
        &BTreeMap::new(),
        &std::collections::BTreeSet::new(),
        false,
        true,
        None,
    )
}

/// C9: the alias scan is ONE text -- the glue emits `ALIAS_SCAN_JS` verbatim and every
/// `list_buffer.mjs` copy (and the built Gradio chunk) carries it byte-identically.
#[test]
fn c9_alias_scan_text_is_one_authority() {
    let fl = WasmType::PtrList(Box::new(WasmType::F64));
    let g = glue(&[export("f", &[fl.clone(), fl.clone()], false)]);
    assert!(
        g.contains(ALIAS_SCAN_JS),
        "the glue must carry the scan text verbatim"
    );
    assert!(
        g.contains("if (__gAliased([p0, p1])) throw __gReprFault("),
        "{g}"
    );
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let mut copies = vec![
        root.join("pythscribe/ffi/list_buffer.mjs"),
        root.join("pythscribe/gradio/wasm_function/frontend/list_buffer.mjs"),
        root.join("pythscribe/streamlit/wasm_component/list_buffer.mjs"),
    ];
    let chunks = root
        .join("pythscribe/gradio/wasm_function/backend/gradio_wasmfunction/templates/component");
    for e in std::fs::read_dir(&chunks).unwrap().flatten() {
        let n = e.file_name().to_string_lossy().to_string();
        if n.starts_with("list_buffer-") && n.ends_with(".js") {
            copies.push(e.path());
        }
    }
    assert_eq!(copies.len(), 4, "{copies:?}");
    // spine 2.7a M-E: the BUILT chunk is a real `gradio cc build` output (no hand edit). The bundler's
    // printer (Oxc) re-prints the module: whitespace/indentation, `const` -> `var` at module scope, and
    // it drops the ONE redundant paren pair of `a === b || (x && y)` (`&&` binds tighter than `||`).
    // The chunk must carry the one text modulo exactly those printer moves -- every token otherwise.
    let squash = |x: &str| -> String {
        x.chars()
            .filter(|c| !c.is_whitespace())
            .collect::<String>()
            .replace("const", "var")
    };
    let printed = ALIAS_SCAN_JS
        .replacen("a === b || (ArrayBuffer", "a === b || ArrayBuffer", 1)
        .replacen(
            "a.byteOffset + a.byteLength);",
            "a.byteOffset + a.byteLength;",
            1,
        );
    assert_eq!(
        printed.len() + 2,
        ALIAS_SCAN_JS.len(),
        "the printed form drops exactly one paren pair"
    );
    for c in &copies {
        let t = std::fs::read_to_string(c).unwrap();
        let built = c.to_string_lossy().contains("templates");
        assert!(
            t.contains(ALIAS_SCAN_JS) || (built && squash(&t).contains(&squash(&printed))),
            "{} lost the alias-scan text",
            c.display()
        );
        // relfix2 (M1a): the copy must REFUSE two aliased list arguments -- judged by running it, never by
        // the spelling of the call (nanprop's read-once record renamed the accessor `args[i]` -> `arg(i)`; the
        // old spelling, kept, would read `undefined` for every list and refuse two DISTINCT lists too).
        let verdict = c9_probe(c, &t);
        assert!(
            verdict.is_ok(),
            "{} never calls the scan: {}",
            c.display(),
            verdict.unwrap_err()
        );
    }
}

/// The export name under which a `list_buffer` copy publishes `call`: `call` in the source modules; the
/// built chunk renames its exports (`export { ..., call as n, ... }`), read from its own export clause.
fn c9_call_export(text: &str) -> String {
    for clause in text.split("export {").skip(1) {
        let clause = &clause[..clause.find('}').unwrap_or(clause.len())];
        for item in clause.split(',') {
            let mut w = item.split_whitespace();
            if let (Some("call"), Some("as"), Some(alias)) = (w.next(), w.next(), w.next()) {
                return alias.to_string();
            }
        }
    }
    "call".to_string()
}

/// C9 behaviour of one copy (relfix2; r2, Codex r1 F2: a COMPLETE kernel, exact per-case verdicts). Import the copy
/// under node and call its `call` against a kernel the shim can run end to end: the exports of a real
/// `WebAssembly.Instance` (a linear `memory`, a mutable i32 `__heap_ptr` global, a bump `__alloc`, and an export
/// `f(p0, p1)`; a plain-object stand-in drifts from what the shim reads) that reads BOTH list records back out of linear memory
/// (`[len:i32][cap:i32][f64...]`), counts its invocations, and returns `10*sum(a) + sum(b) + 1000*len(a) +
/// 100*len(b)`. The verdict is exact per case:
/// - aliased (one list object twice; two OVERLAPPING views of one buffer): the C9 alias `TypeError`, with the
///   kernel NEVER invoked;
/// - distinct (two objects; two equal-valued objects; two DISJOINT views of one buffer): the value computed from
///   the marshalled elements, with the kernel invoked exactly ONCE.
///
/// Round 1 accepted "anything but the alias error" on the distinct arm against a kernel that could complete no
/// call, so a copy that refused distinct lists for another reason, or scanned only when no allocator exists,
/// was judged GREEN (plans/RCA_relfix2.md R2.2 F2).
fn c9_probe(module: &std::path::Path, text: &str) -> Result<(), String> {
    const PROBE: &str = r#"
import { pathToFileURL } from "node:url";
const [, , path, name] = process.argv;
const m = await import(pathToFileURL(path).href);
const call = m[name];
if (typeof call !== "function") { console.log(JSON.stringify({ error: `no export ${name}` })); process.exit(0); }
// The kernel is a REAL WebAssembly instance, so its exports are what a compiled module's are: a frozen exports
// object, a `WebAssembly.Memory` `memory` and a mutable i32 `WebAssembly.Global` `__heap_ptr`, which the shim reads
// through the captured `WebAssembly.Global.prototype.value` accessor (a plain `{ value }` stand-in fails that brand
// check). The module defines `memory` (1 page) and `__heap_ptr` (= 1024) and re-exports two host functions: a bump
// `__alloc` and the kernel `f`.
const vec = (s) => [s.length, ...Array.from(s, (c) => c.charCodeAt(0))];
const sec = (id, body) => [id, body.length, ...body];
const bytes = new Uint8Array([
  0x00, 0x61, 0x73, 0x6d, 0x01, 0x00, 0x00, 0x00,
  ...sec(1, [2, 0x60, 1, 0x7f, 1, 0x7f, 0x60, 2, 0x7f, 0x7f, 1, 0x7c]), // (i32) -> i32; (i32, i32) -> f64
  ...sec(2, [2, ...vec("env"), ...vec("__alloc"), 0, 0, ...vec("env"), ...vec("f"), 0, 1]),
  ...sec(5, [1, 0, 1]),
  ...sec(6, [1, 0x7f, 1, 0x41, 0x80, 0x08, 0x0b]), // (global (mut i32) (i32.const 1024))
  ...sec(7, [4, ...vec("memory"), 2, 0, ...vec("__heap_ptr"), 3, 0, ...vec("__alloc"), 0, 0, ...vec("f"), 0, 1]),
]);
let calls = 0;
let ex = null;
const env = {
  __alloc(n) { const heap = ex.__heap_ptr, mem = ex.memory; const p = heap.value; heap.value = p + n; while (heap.value > mem.buffer.byteLength) mem.grow(1); return p; },
  f(p0, p1) {
    calls++;
    const dv = new DataView(ex.memory.buffer);
    const read = (p) => { const n = dv.getInt32(p, true); let s = 0; for (let k = 0; k < n; k++) s += dv.getFloat64(p + 8 + 8 * k, true); return [n, s]; };
    const [n0, s0] = read(p0), [n1, s1] = read(p1);
    return 10 * s0 + s1 + 1000 * n0 + 100 * n1;
  },
};
ex = (await WebAssembly.instantiate(bytes, { env })).instance.exports;
if (!Object.isFrozen(ex) || !(ex.__heap_ptr instanceof WebAssembly.Global) || !(ex.memory instanceof WebAssembly.Memory)) {
  console.log(JSON.stringify({ error: "the probe kernel is not a real instance" }));
  process.exit(0);
}
const kernel = { exports: ex, rows: null };
const xs = [1.5, 2.5];
const buf = new Float64Array([1, 2, 3, 4]);
const cases = [
  ["aliased_same", [xs, xs]],
  ["aliased_views", [buf.subarray(0, 3), buf.subarray(2, 4)]],
  ["distinct", [[1.5], [2.5]]],
  ["distinct_equal", [[1.5], [1.5]]],
  ["distinct_views", [buf.subarray(0, 2), buf.subarray(2, 4)]],
];
const out = {};
for (const [k, args] of cases) {
  calls = 0;
  ex.__heap_ptr.value = 1024;
  try { const v = call(kernel, "f", ["list[float]", "list[float]"], args, { returnType: "float" }); out[k] = `value:${v.value}:${calls}`; }
  catch (e) { out[k] = (e instanceof TypeError && /list arguments alias one object/.test(e.message)) ? `alias:${calls}` : `other:${calls}:${e && e.message}`; }
}
console.log(JSON.stringify(out));
"#;
    const WANT: &str = r#"{"aliased_same":"alias:0","aliased_views":"alias:0","distinct":"value:1117.5:1","distinct_equal":"value:1116.5:1","distinct_views":"value:2237:1"}"#;
    // one directory per call: the C9 test and its paired control run concurrently in one process
    static SEQ: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
    let seq = SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("pyths_c9_probe_{}_{seq}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let probe = dir.join("probe.mjs");
    std::fs::write(&probe, PROBE).unwrap();
    let o = std::process::Command::new("node")
        .arg(&probe)
        .arg(module)
        .arg(c9_call_export(text))
        .output()
        .expect("node must be on PATH (the C9 copies are judged by running them)");
    let _ = std::fs::remove_dir_all(&dir);
    let stdout = String::from_utf8_lossy(&o.stdout).trim().to_string();
    if stdout == WANT {
        Ok(())
    } else {
        Err(format!(
            "C9 verdicts {stdout} (want {WANT}); stderr: {}",
            String::from_utf8_lossy(&o.stderr)
                .lines()
                .take(3)
                .collect::<Vec<_>>()
                .join(" | ")
        ))
    }
}

/// The paired control of the C9 behaviour check (relfix2; r2 adds the review's two mutants). Each mutant of the
/// scan condition, applied to a scratch copy of the pip shim, must be judged RED by the same probe:
/// - `skipped`: the scan is not called;
/// - `misread`: the scan reads every list as `undefined` (a record read by a wrong accessor);
/// - `reject_all`: every call with two lists is refused as aliased;
/// - `reject_distinct` (Codex r1 F2, mutant A): distinct lists are refused with some OTHER error;
/// - `alloc_gated` (Codex r1 F2, mutant B): the scan runs only when the module has no `__alloc`, so with an
///   allocator an aliased call is marshalled apart.
///
/// A mutant that does not apply is a harness error.
#[test]
fn c9_probe_is_red_on_a_copy_that_skips_or_misreads_the_scan() {
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let src = std::fs::read_to_string(root.join("pythscribe/ffi/list_buffer.mjs")).unwrap();
    let dir = std::env::temp_dir().join(format!("pyths_c9_ctl_{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let clean = dir.join("clean.mjs");
    std::fs::write(&clean, &src).unwrap();
    assert_eq!(
        c9_probe(&clean, &src),
        Ok(()),
        "the unmutated copy must be GREEN"
    );
    // the whole scan call expression, located by its callee and closed by paren depth. The callee is the name
    // `ALIAS_SCAN_JS` itself defines last (the scan the copy must carry verbatim), and the argument is whatever
    // expression the copy passes, so the control follows the shim's spelling of the call instead of pinning one.
    let callee = ALIAS_SCAN_JS
        .rsplit("const ")
        .next()
        .and_then(|d| d.split(" = ").next())
        .unwrap();
    assert_eq!(callee, "__gAliased", "ALIAS_SCAN_JS defines the scan last");
    let call_site = format!("{callee}(");
    assert_eq!(
        src.matches(&call_site).count(),
        1,
        "the shim has ONE scan call site"
    );
    let start = src.find(&call_site).unwrap();
    let mut depth = 0usize;
    let mut end = start;
    for (k, ch) in src[start..].char_indices() {
        match ch {
            '(' => depth += 1,
            ')' => {
                depth -= 1;
                if depth == 0 {
                    end = start + k + 1;
                    break;
                }
            }
            _ => {}
        }
    }
    assert!(end > start, "the scan call never closes");
    let scan = &src[start..end];
    let scan_arg = &scan[call_site.len()..scan.len() - 1];
    assert!(!scan_arg.trim().is_empty(), "the scan call passes no list");
    let with = |e: &str| format!("{}{e}{}", &src[..start], &src[end..]);
    for (tag, mutant) in [
        ("skipped", with("false")),
        (
            "misread",
            with(&format!("{callee}(({scan_arg}).map(() => undefined))")),
        ),
        ("reject_all", with("true")),
        (
            "reject_distinct",
            with(&format!(
                "({scan} || (() => {{ throw new Error(\"distinct lists refused\"); }})())"
            )),
        ),
        (
            "alloc_gated",
            with(&format!("(typeof ex.__alloc !== \"function\" && {scan})")),
        ),
    ] {
        assert_ne!(mutant, src, "the `{tag}` mutant did not apply");
        let p = dir.join(format!("{tag}.mjs"));
        std::fs::write(&p, &mutant).unwrap();
        let v = c9_probe(&p, &mutant);
        assert!(
            v.is_err(),
            "the `{tag}` mutant stayed GREEN: the C9 probe is vacuous"
        );
    }
    let _ = std::fs::remove_dir_all(&dir);
}

/// C9: the scan is emitted only where it is needed -- an export with >= 2 list params; a
/// single-list export (the m2_marshal hot path) pays nothing. #493b Mb1a: an ARRAY-KERNEL export
/// with two list params takes the scan like any other (the frozen marshal exemption is gone).
#[test]
fn c9_scan_scope() {
    let fl = WasmType::PtrList(Box::new(WasmType::F64));
    let one = glue(&[export("f", &[fl.clone(), WasmType::F64], false)]);
    assert!(
        !one.contains("__gAliased"),
        "a single-list export pays nothing"
    );
    let ak = glue(&[export("f", &[fl.clone(), fl.clone()], true)]);
    assert!(
        ak.contains("__gAliased"),
        "#493b Mb1a: an array-kernel export with two list params takes the alias scan"
    );
}

/// #709: the Array storage-sharing check is ONE text (`ARRAY_SHARE_JS`): the glue emits it verbatim, with one
/// check per Array pair of which the kernel writes one (none when it writes neither), and the three
/// `list_buffer.mjs` copies carry it byte-identically.
#[test]
fn arralias1_share_text_is_one_authority() {
    use crate::bridge::ARRAY_SHARE_JS;
    let arr = |ndim| WasmType::PtrArray {
        dtype: pyths_types::types::ArrayDtype::Float64,
        ndim,
    };
    let with = |mutates: Vec<usize>| {
        let mut e = export("f", &[arr(1), arr(2), WasmType::I64, arr(1)], true);
        e.mutates = mutates;
        glue(&[e])
    };
    let g = with(vec![1]);
    assert!(g.contains(ARRAY_SHARE_JS), "{g}");
    for pair in ["p0, __ge_0, p1, __ge_1", "p1, __ge_1, p3, __ge_3"] {
        assert!(
            g.contains(&format!("if (__gArrShare({pair})) throw __gShareFault(")),
            "{g}"
        );
    }
    assert!(
        !g.contains("__gArrShare(p0, __ge_0, p3,"),
        "a pair the kernel writes neither of is not checked: {g}"
    );
    assert!(
        !with(vec![]).contains("__gArrShare"),
        "no written Array param: nothing emitted"
    );
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    for c in [
        "pythscribe/ffi/list_buffer.mjs",
        "pythscribe/gradio/wasm_function/frontend/list_buffer.mjs",
        "pythscribe/streamlit/wasm_component/list_buffer.mjs",
    ] {
        let t = std::fs::read_to_string(root.join(c)).unwrap();
        assert!(
            t.contains(ARRAY_SHARE_JS),
            "{c} lost the Array storage-sharing text"
        );
        assert!(
            t.contains("&& __gArrShare(arg(i), ext[i], arg(j), ext[j])) throw __gShareFault("),
            "{c} never calls it"
        );
    }
}
