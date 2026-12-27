//! #568 -- negating a float binding must keep the float box.
//!
//! Root: `infer_type` had no arm for unary `-` / `+`, so `z = -0.0` (any negated float literal or
//! float expression) recorded `z` as Unknown while its compare kind stayed Num; `-z` then took
//! the bare `(-z)` arm, which unwraps the PyFloat box via valueOf (repr `0`, CPython `0.0`). Fix:
//! the unary Float arm in `infer_type` (part (a)).
//!
//! Part (b) (an aug-assign re-recording its target's type) is NOT in this change: a
//! flow-insensitive rebind is silently wrong on a conditional / zero-trip path
//! (`t = 0; if c: t += 1.5` with c False printed `0.0`, CPython `0`). It is split out to
//! #574 (a control-flow join for Assign AND AugAssign); aug-assign recording is
//! byte-identical to main here.
//!
//! Pins, on the emitted JS text:
//! - a negated-float binding negates through the float branch `__pyF(-__reqNum(x))`;
//! - CONTROLS: an int binding, an int aug-assign and a negated int binding emit the int negation
//!   `pyNeg(x)` (the #569 lowering), never the float box, and `|| 0` appears nowhere;
//! - CONTROL (part (b) stays out): a float aug-assign on a conditional / zero-trip path never
//!   records the target as Float (the reviewer's silent-wrong witnesses);
//! - MUTANT control: the pre-fix bare emission for the witness is rejected by the same pin.
//!   The end-to-end control is the CPython differential corpus `negfloat_568.json` (10 rows RED on
//!   the pre-fix compiler, GREEN here; the 5 aug-assign rows are `_skip`-pinned to main's value).

fn compile(source: &str) -> String {
    let module = pyths_parser::parse(source).expect("parse failed");
    pyths_codegen_js::codegen(&module)
}

/// THE pin: the float negation branch for `name`, never the bare `(-name)`.
fn assert_float_neg(js: &str, name: &str) {
    let float_form = format!("__pyF(-__reqNum({name}))");
    let bare = format!("(-{name})");
    assert!(
        js.contains(&float_form),
        "expected the float branch `{float_form}`:\n{js}"
    );
    assert!(
        !js.contains(&bare),
        "a float binding must not take the bare `{bare}`:\n{js}"
    );
}

fn assert_bare_int_neg(js: &str, name: &str) {
    // the int negation lowering (#569 / n569a): `pyNeg(x)`, whose plain-Number check gives the
    // int 0 for an int zero; never the bare `(-x)` (JS -0) and never the float box
    let lowered = format!("pyNeg({name})");
    assert!(
        js.contains(&lowered) && !js.contains(&format!("(-{name})")),
        "an int binding negates through `{lowered}` (#569):\n{js}"
    );
    assert!(
        !js.contains(&format!("__pyF(-__reqNum({name}))")),
        "an int binding must not be boxed as a float:\n{js}"
    );
    assert!(
        !js.contains("|| 0"),
        "no int `-0` normalisation anywhere (#569):\n{js}"
    );
}

#[test]
fn negated_float_literal_binding_negates_through_the_float_branch() {
    assert_float_neg(&compile("z = -0.0\ny = -z\n"), "z");
    assert_float_neg(&compile("w = -2.0\ny = -w\n"), "w");
    assert_float_neg(&compile("w = +2.0\ny = -w\n"), "w");
    assert_float_neg(&compile("m = -0.0\nm2 = -m\ny = -m2\n"), "m2");
    assert_float_neg(&compile("x4 = -(-2.0)\ny = -x4\n"), "x4");
    assert_float_neg(&compile("def g():\n    z = -0.0\n    return -z\n"), "z");
}

#[test]
fn control_int_bindings_keep_mains_bare_form() {
    assert_bare_int_neg(&compile("x = 0\ny = -x\n"), "x");
    assert_bare_int_neg(&compile("n = 0\nn += 1\ny = -n\n"), "n");
    assert_bare_int_neg(&compile("n = 5\nn //= 2\ny = -n\n"), "n");
    assert_bare_int_neg(&compile("q = -2\nr = -q\n"), "q");
    assert_bare_int_neg(&compile("z = -0\nr = -z\n"), "z");
}

#[test]
fn control_collection_aug_assign_keeps_the_collection_type() {
    // an in-place `+=` on a list keeps it a list whatever the RHS is: `if lst:` stays pyBool and
    // the list fast paths stay available (no demotion to Unknown).
    let js = compile("lst = [1]\nlst += (2,)\nif lst:\n    print(len(lst))\n");
    assert!(js.contains("pyBool(lst)"), "{js}");
}

/// Part (b) stays out (#574): a float aug-assign that may not run (an `if` arm, a
/// zero-trip loop) must not make `t` Float at the join -- that emission printed `0.0` / `-0.0`
/// where CPython prints `0`. A correct control-flow join keeps this green (it demotes, it never
/// promotes to Float).
#[test]
fn control_conditional_float_aug_assign_is_not_recorded_float() {
    let cond = compile(
        "def g2(c):
    t = 0
    if c:
        t += 1.5
    return -t
",
    );
    assert!(
        !cond.contains("__pyF(-__reqNum(t))"),
        "conditional aug-assign must not make t Float:
{cond}"
    );
    let zero_trip = compile(
        "def tot(n):
    total = 0
    for i in range(n):
        total += 0.5
    return -total
",
    );
    assert!(
        !zero_trip.contains("__pyF(-__reqNum(total))"),
        "zero-trip aug-assign must not make total Float:
{zero_trip}"
    );
}

/// Anti-vacuity MUTANT control: the pre-#568 emission for the witness is the bare `(-z)`; the
/// pin must reject it.
#[test]
fn mutant_pre_fix_bare_form_goes_red() {
    let js = compile("z = -0.0\ny = -z\n");
    let mutant = js.replacen("__pyF(-__reqNum(z))", "(-z)", 1);
    assert_ne!(
        mutant, js,
        "the mutant must differ from the shipped emission"
    );
    let red = std::panic::catch_unwind(|| assert_float_neg(&mutant, "z"));
    assert!(
        red.is_err(),
        "the pre-fix bare form must be rejected (vacuous pin otherwise)"
    );
}
