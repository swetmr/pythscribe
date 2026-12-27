//! #493a paired controls (validation d′; review S4), M0 → M1. The `cfg(test)` mutants of
//! `emit::numrepr` are flipped here, in-crate, so `cargo test --workspace` (the release.sh
//! `cargo-test` gate) runs every RED-proof — no feature flag that no gate passes. The mutants
//! are thread-local: a flip never reaches a unit test on another thread.
//!
//! M1 controls:
//!   * the agreement check (A1 vs BASE outside the declared M1 cells) is load-bearing
//!     (`COMPARE_IS_INT`);
//!   * the M1 pre-scan admission SPOT is load-bearing (`PRESCAN_BASE_LIVE`);
//!   * NC1 (`BIND_LOCAL_CONVERT`): W9 through the mutated emitter returns `7.0` ≠ CPython `7`;
//!   * NC2 (`BIND_RETURN_TRUTHINESS`): W4 through the mutated emitter returns `true` ≠ `2.5`;
//!   * `numrepr_bind_table`: every binding-site kind × every repr pair has an entry, and the only
//!     Identity entries are `r → r` for a non-`Mixed` `r` (no Convert outcome exists unmutated);
//!
//! #493b Mb1a deleted the #493a A5 freeze with its controls NC-Z1 / NC-Z2 (the frozen lowering
//! and the Z.2 call refusal no longer exist); the element cells' controls are in
//! `numrepr_np_controls` and the pip SPOTs (validation V1/V6).

use crate::emit::numrepr::{
    bind, Bind, BindSite, NumRepr, BIND_LOCAL_CONVERT, BIND_RETURN_TRUTHINESS, COMPARE_IS_INT,
    PRESCAN_BASE_LIVE,
};
use crate::{codegen_wasm, numrepr_report};

const WITNESSES: &str = include_str!("../tests/fixtures/numrepr_prescan_witnesses.py");

fn with_mutant<T>(
    m: &'static std::thread::LocalKey<std::cell::Cell<bool>>,
    f: impl FnOnce() -> T,
) -> T {
    m.with(|c| c.set(true));
    let out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
    m.with(|c| c.set(false));
    out.unwrap_or_else(|e| std::panic::resume_unwind(e))
}

fn compiled(src: &str) -> Vec<String> {
    let mut v = codegen_wasm(&pyths_parser::parse(src).unwrap()).compiled_functions;
    v.sort();
    v
}

/// Compile `src` and call `name(args)` under wasmi; `None` if `name` was not admitted.
fn run(src: &str, name: &str, args: &[wasmi::Val]) -> Option<wasmi::Val> {
    let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
    if !out.compiled_functions.iter().any(|f| f == name) {
        return None;
    }
    let engine = wasmi::Engine::default();
    let module = wasmi::Module::new(&engine, &out.wasm[..]).expect("valid module");
    let mut store = wasmi::Store::new(&engine, ());
    let linker = <wasmi::Linker<()>>::new(&engine);
    let inst = linker
        .instantiate(&mut store, &module)
        .expect("instantiate")
        .start(&mut store)
        .expect("start");
    let f = inst.get_func(&store, name).expect("export");
    let mut res = [wasmi::Val::I32(0)];
    let n = f.ty(&store).results().len();
    f.call(&mut store, args, &mut res[..n]).expect("call");
    Some(res[0].clone())
}

/// NC-A1 (expr_type lane): under `COMPARE_IS_INT` A1 says a comparison is an int while BASE
/// says bool; the agreement check MUST record the disagreement (a cell M1 does not change).
#[test]
fn agreement_check_is_load_bearing() {
    let module = pyths_parser::parse("def f(a: int) -> bool:\n    return a > 0\n").unwrap();
    let clean = numrepr_report(&module);
    assert!(
        clean.disagreements.is_empty(),
        "clean: {:?}",
        clean.disagreements
    );
    let mutated = with_mutant(&COMPARE_IS_INT, || numrepr_report(&module));
    assert!(
        mutated
            .disagreements
            .iter()
            .any(|d| d.contains("compare A1=I64 BASE=I32")),
        "the mutant must be RECORDED as a disagreement: {:?}",
        mutated.disagreements
    );
}

/// The M1 admitted set of the pre-scan witnesses (each `# ---` section is its own module):
/// `boolsum`/`absloc`/`forloc`/`crossparam` are admitted (A1 types the local exactly, and the
/// value is CPython's — see `prescan_witnesses_run_cpython_values`), `bs`/`bl` are refused by
/// D2 (a `bool`/int value under the other annotation), never a silent wrong value.
pub(crate) fn m1_prescan_admitted() -> Vec<Vec<String>> {
    vec![
        vec!["boolsum".to_string()],
        vec!["absloc".to_string()],
        vec!["forloc".to_string()],
        vec!["crossparam".to_string(), "g".to_string()],
        vec![],
        vec![],
    ]
}

fn sections() -> Vec<&'static str> {
    let s: Vec<&str> = WITNESSES.split("# ---\n").collect();
    assert_eq!(s.len(), 6, "six witness modules");
    s
}

/// Paired control of `numrepr_agreement::prescan_witnesses_admitted_set_is_m1`: with the pre-scan
/// answering BASE again (the M0 behaviour), the admitted set MUST differ from M1's.
#[test]
fn prescan_admission_spot_is_load_bearing() {
    let clean: Vec<Vec<String>> = sections().iter().map(|s| compiled(s)).collect();
    assert_eq!(clean, m1_prescan_admitted(), "clean admitted set is M1's");
    let mutant: Vec<Vec<String>> = sections()
        .iter()
        .map(|s| with_mutant(&PRESCAN_BASE_LIVE, || compiled(s)))
        .collect();
    assert_ne!(
        mutant,
        m1_prescan_admitted(),
        "the admission SPOT must go RED under the BASE pre-scan"
    );
}

/// The admitted pre-scan witnesses return CPython's value (run through wasmi): `boolsum(True,
/// True)` = 2, `absloc(-3)` = 3, `forloc(0)` = 4.0, `crossparam(0)` = 7.
#[test]
fn prescan_witnesses_run_cpython_values() {
    use wasmi::Val::*;
    let s = sections();
    assert!(matches!(
        run(s[0], "boolsum", &[I32(1), I32(1)]),
        Some(I64(2))
    ));
    assert!(matches!(run(s[1], "absloc", &[I64(-3)]), Some(I64(3))));
    match run(s[2], "forloc", &[I64(0)]) {
        Some(F64(v)) => assert_eq!(f64::from(v), 4.0),
        other => panic!("forloc: {other:?}"),
    }
    assert!(matches!(run(s[3], "crossparam", &[I64(0)]), Some(I64(7))));
    assert!(
        run(s[4], "bs", &[I32(1), I32(1)]).is_none(),
        "bs is refused (D2)"
    );
    assert!(
        run(s[5], "bl", &[I64(2), I64(1)]).is_none(),
        "bl is refused (D2)"
    );
}

const W9: &str = "def f(a: int) -> float:\n    x: float = a\n    return x\n";
const W4: &str = "def f(a: float) -> bool:\n    return a\n";

/// NC1: A2 binding sites never convert. Clean: W9 is refused (CPython returns the int 7).
/// Under `BIND_LOCAL_CONVERT` the `x: float = a` widening is back and W9 returns 7.0 — RED.
#[test]
fn nc1_binding_sites_never_convert() {
    assert!(
        run(W9, "f", &[wasmi::Val::I64(7)]).is_none(),
        "clean: W9 refused"
    );
    match with_mutant(&BIND_LOCAL_CONVERT, || run(W9, "f", &[wasmi::Val::I64(7)])) {
        Some(wasmi::Val::F64(v)) => assert_eq!(f64::from(v), 7.0, "the mutant widens"),
        other => panic!("NC1 must go RED (W9 admitted and widened to 7.0): {other:?}"),
    }
}

/// NC2: returns never coerce (D2). Clean: W4 is refused (CPython returns 2.5). Under
/// `BIND_RETURN_TRUTHINESS` the #489 lowering is back and W4 returns true — RED.
#[test]
fn nc2_returns_never_coerce() {
    assert!(
        run(W4, "f", &[wasmi::Val::F64(2.5f64.into())]).is_none(),
        "clean: W4 refused"
    );
    match with_mutant(&BIND_RETURN_TRUTHINESS, || {
        run(W4, "f", &[wasmi::Val::F64(2.5f64.into())])
    }) {
        Some(wasmi::Val::I32(1)) => {}
        other => panic!("NC2 must go RED (W4 admitted, returns true): {other:?}"),
    }
}

/// The spec's Identity cells of A2 (requirements §2 "A2 extensions"), restated INDEPENDENTLY of
/// `bind`: the diagonal `r → r` for a non-`Mixed` `r`; the OD4(a) `HostReturn` rows (an element
/// crosses as the Python scalar of the SAME kind: `Np(u8|i32|i64) → Int`, `Np(f32|f64) → Float`,
/// `Np(bool) → Bool`, `NpAgree(k) → P(k)`); and the agreement join into an INTERNAL slot
/// (`P(k)` / `N(k)` → `NpAgree(k)` at a local / annotated / augmented binding).
fn spec_identity(site: BindSite, from: NumRepr, slot: NumRepr) -> bool {
    use crate::emit::numrepr::{Ak, Dt};
    use NumRepr::*;
    if from == slot {
        return from != Mixed;
    }
    match site {
        BindSite::HostReturn => matches!(
            (from, slot),
            (Np(Dt::U8 | Dt::I32 | Dt::I64), Int)
                | (Np(Dt::F32 | Dt::F64), Float)
                | (Np(Dt::Bool), Bool)
                | (NpAgree(Ak::I64), Int)
                | (NpAgree(Ak::F64), Float)
                | (NpAgree(Ak::Bool), Bool)
        ),
        BindSite::Local | BindSite::AnnLocal | BindSite::AugLocal => matches!(
            (from, slot),
            (Int | Np(Dt::I64), NpAgree(Ak::I64))
                | (Float | Np(Dt::F64), NpAgree(Ak::F64))
                | (Bool | Np(Dt::Bool), NpAgree(Ak::Bool))
        ),
        _ => false,
    }
}

/// `numrepr_bind_table`: A2 has an entry for EVERY site kind × EVERY repr pair (14 × 14 × 14);
/// the Identity entries are EXACTLY the spec's (`spec_identity`); every other entry is a Refuse
/// naming the A2 site. (No Convert outcome exists without a test mutant.)
#[test]
fn numrepr_bind_table() {
    let mut n = 0;
    let mut identities = 0;
    for site in BindSite::ALL {
        for from in NumRepr::ALL {
            for slot in NumRepr::ALL {
                n += 1;
                match bind(site, from, slot) {
                    Bind::Identity => {
                        identities += 1;
                        assert!(
                            spec_identity(site, from, slot),
                            "{site:?}: {from:?} -> {slot:?} must not be Identity"
                        )
                    }
                    Bind::Refuse(msg) => {
                        assert!(
                            !spec_identity(site, from, slot),
                            "{site:?}: {from:?} -> {slot:?} must be Identity"
                        );
                        assert!(
                            msg.contains(&format!("[A2 bind:{site:?}]"))
                                && msg.contains("not supported on the WASM fast path"),
                            "{msg}"
                        );
                    }
                    other => panic!("{site:?}: {from:?} -> {slot:?}: unmutated {other:?}"),
                }
            }
        }
    }
    assert_eq!(n, 14 * 14 * 14, "the table is total");
    // 14 sites × 13 diagonal cells + 9 HostReturn element rows (6 `Np(d)` + 3 `NpAgree(k)`)
    // + 3 internal sites × 6 agreement-join rows
    assert_eq!(
        identities,
        14 * 13 + 9 + 3 * 6,
        "the Identity cells are exactly the spec's"
    );
}

/// Paired control of `numrepr_bind_table`: a mutated table (NC1's Convert cell) is caught.
#[test]
fn numrepr_bind_table_control_goes_red() {
    let caught = with_mutant(&BIND_LOCAL_CONVERT, || {
        std::panic::catch_unwind(numrepr_bind_table).is_err()
    });
    assert!(caught, "the bind-table test must go RED on a Convert cell");
}

/// #493b Mb1a (the flip of #493a NC-Z1): an array kernel is lowered by A1/A2/D2 like every other
/// function. `k` returns an int64 element under `-> float`: `bind(HostReturn, Np(int64), Float)` is
/// Refuse (requirements §2 "HostReturn rows"), so `k` is NOT admitted (pip runs the exact CPython
/// body); the same body under `-> int` is Identity and admitted.
#[test]
fn unfrozen_array_kernel_takes_d2() {
    let src = "def k(a: Array[int64, 1]) -> float:\n    return a[0]\n";
    assert!(
        compiled(src).is_empty(),
        "D2 refuses the int64 element under -> float"
    );
    let ok = "def k(a: Array[int64, 1]) -> int:\n    return a[0]\n";
    assert_eq!(
        compiled(ok),
        vec!["k".to_string()],
        "the Identity row admits k"
    );
}

/// #493b Mb1a (the flip of #493a NC-Z2, requirements §2 "Unfreeze"): the Z.2 call refusal is gone
/// and the element A2 rules decide: `z2_helper(a[0])` binds an `Np(float64)` value into a `Float`
/// slot, which is `Refuse` (`bind(Arg, Np(float64), Float)`): the kernel stays on the exact fallback
/// (CPython raises `ZeroDivisionError` where the Float cell would raise too; but the callee would
/// apply one view's cells to a value of the other view), while the scalar helper is admitted.
#[test]
fn unfrozen_array_kernel_arg_bind_refuses_np_into_float() {
    let src = "def z2_helper(x: float) -> float:\n    return x / 0.0\n\ndef k2(a: Array[float64]) -> float:\n    return z2_helper(a[0])\n";
    let out = codegen_wasm(&pyths_parser::parse(src).unwrap());
    assert!(
        out.compiled_functions.iter().any(|f| f == "z2_helper")
            && !out.compiled_functions.iter().any(|f| f == "k2"),
        "the A2 Arg rule refuses k2 only: {:?}",
        out.compiled_functions
    );
    let why = out
        .rejected_functions
        .iter()
        .find(|(f, _)| f == "k2")
        .map(|(_, r)| r.clone())
        .expect("k2 carries a rejection reason");
    assert!(
        why.contains("bind:Arg") && why.contains("numpy.float64"),
        "the reason is the A2 Arg bind of an Np value: {why}"
    );
}
