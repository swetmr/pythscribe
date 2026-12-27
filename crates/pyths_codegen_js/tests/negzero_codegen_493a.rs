//! The JS backend's int negative-zero lowering (#569 / n569a): a Python `int` is never `-0`.
//!
//! CPython builds every int result from a C integer (`long_neg`, `long_mul` in
//! `Objects/longobject.c`), so `-0`, `-False` and `0 * -5` are the int `0`. The JS lowerings that
//! stand in for them, unary `-` and `*`, return `-0`. The compiler therefore emits:
//! - a literal int zero under unary minus (`-0`, `-False`) folded to `0`; a non-zero int literal
//!   keeps the bare `(-5)` / `(-true)` (it cannot be zero);
//! - every other provably-numeric operand through `pyNeg(x)`, whose first check negates a plain
//!   Number with the int-zero rule and whose other arms keep a boxed float a float (so an
//!   untrusted `int` annotation receiving `0.0` still negates as a float). The bare `(-x)`
//!   lowering no longer exists for a non-literal operand;
//! - a bounded int product that can be `-0` (its range holds 0 and an operand can be negative)
//!   as `((a * b) + 0)`; never `|| 0`, which would turn the NaN of `a.length * 2` (a `list`
//!   annotation receiving a dict) into a silent `0`.
//!
//! The runtime half (pyNeg, pyNeg, __intBin, pyInt, pyRound, math, json) is judged by the
//! generated differential sweep `tests/differential/generators/int_negzero_569a.py`.
//!
//! CONTROLS: a Float-inferred operand still emits `__pyF(-__reqNum(f))`; an `Array[float64]`
//! subscript still routes through the generic helpers. MUTANT controls: main's bare `(-x)` /
//! `(-0)` and an unguarded `0 * (-5)` must each be rejected by the same pins.

fn compile(source: &str) -> String {
    let module = pyths_parser::parse(source).expect("parse failed");
    pyths_codegen_js::codegen(&module)
}

fn line_with<'a>(js: &'a str, needle: &str) -> &'a str {
    js.lines()
        .find(|l| l.contains(needle))
        .unwrap_or_else(|| panic!("no emitted line contains `{needle}`:\n{js}"))
}

/// THE pin for a negated non-literal numeric operand: it goes through `pyNeg(<operand>)`,
/// main's bare `(-<operand>)` is absent, and `|| 0` appears nowhere.
fn assert_neg_lowered(js: &str, operand: &str) {
    assert!(
        js.contains(&format!("pyNeg({operand})")),
        "expected `pyNeg({operand})`:\n{js}"
    );
    assert!(
        !js.contains(&format!("(-{operand})")),
        "the bare `(-{operand})` can be JS -0 for an int zero:\n{js}"
    );
    assert!(!js.contains("|| 0"), "no `|| 0` may be emitted:\n{js}");
}

#[test]
fn literal_int_zero_folds_to_zero() {
    let js = compile("z = -0\nw = -False\nv = -True\n");
    assert_eq!(line_with(&js, "let z").trim(), "export let z = 0;");
    assert_eq!(line_with(&js, "let w").trim(), "export let w = 0;");
    assert_eq!(line_with(&js, "let v").trim(), "export let v = (-true);");
    assert!(
        !js.contains("pyNeg("),
        "a literal operand needs no helper:\n{js}"
    );
}

#[test]
fn unary_minus_on_nonzero_int_literal_stays_bare() {
    let js = compile("y = -5\n");
    assert_eq!(line_with(&js, "let y").trim(), "export let y = (-5);");
    assert!(!js.contains("pyNeg("), "{js}");
}

#[test]
fn num_variable_negates_through_the_helper() {
    let js = compile("x = 0\ny = -x\n");
    assert_neg_lowered(&js, "x");
}

#[test]
fn int_annotated_param_negates_through_the_helper() {
    // `int` is an untrusted annotation: `fneg(0.0)` must still give -0.0 and `fneg(2.0)` -2.0,
    // which pyNeg's boxed-float arm gives.
    let js = compile("def fneg(x: int):\n    return -x\n");
    assert_neg_lowered(&js, "x");
}

#[test]
fn global_rebound_in_another_scope_negates_through_the_helper() {
    let js = compile("G = 0\ndef rb():\n    global G\n    G = 0.0\ny = -G\n");
    assert_neg_lowered(&js, "G");
}

#[test]
fn wasm_twin_local_copy_of_annotated_param_negates_through_the_helper() {
    let js = compile("def h(a: int, b: int) -> int:\n    c = a\n    return -c\n");
    assert_neg_lowered(&js, "c");
}

#[test]
fn double_negation_is_canonical() {
    // `--0`: the inner literal zero folds; the outer negation of that expression is the helper.
    let js = compile("a = --0\nx = 0\nc = -(-x)\n");
    assert_eq!(line_with(&js, "let a").trim(), "export let a = pyNeg(0);");
    assert!(
        js.contains("pyNeg(pyNeg(x))"),
        "double negation of a Num name:\n{js}"
    );
}

/// THE pin for the bounded product `y = 0 * -5`: inline, guarded by `+ 0`, never `|| 0`.
fn assert_product_guarded(js: &str) {
    let l = line_with(js, "let y");
    assert!(
        l.contains("((0 * (-5)) + 0)"),
        "a bounded product that can be JS -0 gets `+ 0`:\n{js}"
    );
    assert!(!js.contains("|| 0"), "never `|| 0`:\n{js}");
    assert!(
        !js.contains("pyMul("),
        "a bounded product stays inline:\n{js}"
    );
}

#[test]
fn bounded_product_that_can_be_neg_zero_adds_plus_zero() {
    assert_product_guarded(&compile("y = 0 * -5\n"));
}

#[test]
fn bounded_product_that_cannot_be_neg_zero_stays_bare() {
    // both operands non-negative: no -0 is possible, the emission is unchanged
    let js = compile("y = 3 * 5\n");
    let l = line_with(&js, "let y");
    assert!(l.contains("(3 * 5)") && !l.contains("+ 0"), "{js}");
    // `len(a) * 2` on a list-ANNOTATED param: `a.length * 2`, NaN for a dict argument, never a silent 0
    let js = compile("def f(a: list):\n    return len(a) * 2\n");
    assert!(js.contains("a.length * 2"), "{js}");
    assert!(!js.contains("|| 0"), "{js}");
}

#[test]
fn control_float_inferred_operand_keeps_the_float_negation() {
    let js = compile("f = 0.0\ng = -f\n");
    assert!(js.contains("__pyF(-__reqNum(f))"), "float negation:\n{js}");
    assert!(!js.contains("pyNeg(f)"), "{js}");
}

#[test]
fn control_array_float64_element_routes_through_generic_helpers() {
    let src = "def k(a: Array[float64], out: Array[float64]) -> float:\n\
               \x20   for i in range(len(a)):\n\
               \x20       out[i] = -a[i]\n\
               \x20       out[i] = a[i] + a[i]\n\
               \x20       out[i] = a[i] * 2\n\
               \x20   return 0.0\n";
    let js = compile(src);
    assert!(js.contains("pyNeg(pyGetItem(a, i))"), "{js}");
    assert!(
        js.contains("pyAdd(pyGetItem(a, i), pyGetItem(a, i))"),
        "{js}"
    );
    assert!(js.contains("pyMul(pyGetItem(a, i), 2)"), "{js}");
    assert!(!js.contains("|| 0"), "{js}");
}

/// Anti-vacuity MUTANT control: main's bare form must be rejected by the pins.
#[test]
fn mutant_bare_negation_goes_red() {
    let js = compile("def fneg(x: int):\n    return -x\nz = -0\n");
    let mutant =
        js.replacen("pyNeg(x)", "(-x)", 1)
            .replacen("export let z = 0;", "export let z = (-0);", 1);
    assert_ne!(
        mutant, js,
        "the mutant must differ from the shipped emission"
    );
    let red = std::panic::catch_unwind(|| assert_neg_lowered(&mutant, "x"));
    assert!(red.is_err(), "main's bare `(-x)` must be rejected");
    let red_lit = std::panic::catch_unwind(|| {
        assert_eq!(line_with(&mutant, "let z").trim(), "export let z = 0;");
    });
    assert!(red_lit.is_err(), "main's `(-0)` must be rejected");
}

/// Anti-vacuity MUTANT control: the unguarded bounded product (main's form) must be rejected.
#[test]
fn mutant_unguarded_product_goes_red() {
    let js = compile("y = 0 * -5\n");
    let mutant = js.replacen("((0 * (-5)) + 0)", "(0 * (-5))", 1);
    assert_ne!(
        mutant, js,
        "the mutant must differ from the shipped emission"
    );
    let red = std::panic::catch_unwind(|| assert_product_guarded(&mutant));
    assert!(
        red.is_err(),
        "the unguarded product must be rejected by the pin"
    );
}
