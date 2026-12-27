//! #737 pins on the emitted JS text, each with its fault control (the fault restores the defect and
//! the same pin goes RED). A fast path keyed on a name's kind applies only where every binding that
//! can reach the read has that kind (`plans/truthkind1/rca.md`).

use crate::test_faults;

const SRC: &str = "\
def acc_loop(n):
    acc = 0.0
    i = 0
    while i < n:
        acc = acc + 1.0
        i = i + 1
    return acc
def down(n: int):
    i = n
    while i > 0:
        i = i - 1
    return i
def tot(xs):
    total = 0
    for x in xs:
        total += x
    if not total:
        return 1
    return 2
def run(factory, flag):
    if flag:
        factory = []
    factory()
def is_one(x: int):
    return x == 1
v = False
def outer():
    def ri():
        return v == 0
    try:
        import math as v
    except Exception:
        pass
    return ri()
class AE(Exception):
    pass
w = False
def rw():
    return w == 0
try:
    raise AE(0)
except AE as w:
    rw()
def go(x, flag):
    if flag:
        x = []
    y = x
    return y()
";

fn js(fault: Option<&str>) -> String {
    test_faults::set_thread(fault);
    let module = pyths_parser::parse(SRC).expect("parse");
    let out = crate::codegen(&module);
    test_faults::set_thread(None);
    out
}

/// A float accumulator (`acc = 0.0; acc = acc + 1.0`) is one kind: its float form stays.
const ACC: &str = "acc = __pyF(__reqNum(acc) + (1));";
/// A name bound from an `int`-annotated parameter and rebound: an annotation is no proof of kind,
/// so its compare dispatches (`do_richcompare`).
const DOWN: &str = "while (pyGt(i, 0)) {";
/// `total = 0; total += x` (x: anything): two kinds, so truthiness goes through `pyBool`.
const TOT: &str = "if ((!pyBool(total))) {";
/// r2: a call of a name with a non-callable record on some binding keeps main's `__pyCall` (the
/// gate never turns that evidence into the raw call).
const CALL: &str = "__pyCall(factory, [])";
/// r2: an annotated one-binding parameter keeps main's strict `===` (an annotation proves nothing).
const ANN: &str = "return (x === 1);";
/// r2: a nested read of a name its enclosing function binds only by a block `let` (an import in
/// `try`) reads the module's `v` in the JS: the module's one-kind record applies, as on main.
const BLOCK: &str = "return (v === 0);";
/// r2: outside its handler a block-`let` except alias reaches no read: the module `w` has one
/// reaching binding, main's form.
const ALIAS: &str = "return (__pyChkGlobal(w, \"w\") === 0);";

/// r3: a name copied from a name whose kinds the gate cannot prove keeps main's record for the
/// general-when-known rows: `y = x` with `x` a list on one path is called through `__pyCall`.
const TRAVEL: &str = "return __pyCall(y, []);";

#[test]
fn test_737_pins_hold() {
    let out = js(None);
    for pin in [ACC, DOWN, TOT, CALL, ANN, BLOCK, ALIAS, TRAVEL] {
        assert!(out.contains(pin), "missing `{pin}`:\n{out}");
    }
}

#[test]
fn test_737_pin_controls_go_red() {
    for (fault, pin) in [
        ("js_tk1_seed_fallback", ACC),
        ("js_tk1_gate_off", TOT),
        ("js_tk1_ungated_off", CALL),
        ("js_tk1_block_frame", BLOCK),
        ("js_tk1_alias_reach", ALIAS),
        ("js_tk1_main_records_off", TRAVEL),
    ] {
        assert!(
            !js(Some(fault)).contains(pin),
            "control {fault}: `{pin}` still emitted"
        );
    }
}
