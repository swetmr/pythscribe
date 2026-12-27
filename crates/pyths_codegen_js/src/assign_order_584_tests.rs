//! #584 -- CPython's assignment evaluation order, per form (T13 SPOTs + paired RED controls).
//!
//! Each SPOT compiles a program through the shipped inline-runtime lowering (`codegen_inline`, the
//! `pyths run` path), runs it under node, and compares stdout with the CPython 3.14 output pinned
//! below (generated with `py -3.14` from the same source). `note(tag, v)` records that a part was
//! evaluated; `boom(tag)` records and raises. CPython's order (the language reference "Assignment
//! statements" + `dis`):
//!   * `t[i] = v` / `t.a = v` / `t[a:b] = v` / `t[i]: T = v`: v, then t (and i / a, b), then store;
//!   * `t[i] op= v`: t, i, LOAD t[i], v, op, store -- target FIRST;
//!   * `t[i]: T` (no value): t and i are evaluated, nothing is stored;
//!   * `a = t[i] = v`: v once, then each target left to right;
//!   * `t[i], u.a = v`: v, UNPACK (every element), then each target left to right.
//!
//! The paired controls (`js_assign_target_before_rhs`, `js_ann_target_eval_drop`) restore the
//! pre-fix lowering and must turn exactly the order-sensitive SPOTs RED with the pre-fix value.

use crate::test_faults;
use std::process::Command;

const PRE: &str = "log = []
def note(tag, v):
    log.append(tag)
    return v
def boom(tag):
    log.append(tag)
    raise ValueError(tag)
class O:
    def __init__(self):
        self.p = 10
xs = [0, 1, 2]
o = O()
";

/// (id, statement, CPython 3.14 stdout, pre-fix (target-first) stdout or None if order-insensitive)
const SPOTS: &[(&str, &str, &str, Option<&str>)] = &[
    (
        "sub",
        "xs[note('i', 0)] = boom('v')",
        "['v', 'VE'] [0, 1, 2] 10",
        Some("['i', 'v', 'VE'] [0, 1, 2] 10"),
    ),
    (
        "attr",
        "note('a', o).p = boom('v')",
        "['v', 'VE'] [0, 1, 2] 10",
        Some("['a', 'v', 'VE'] [0, 1, 2] 10"),
    ),
    (
        "slice",
        "note('a', xs)[note('lo', 0):note('hi', 1)] = boom('v')",
        "['v', 'VE'] [0, 1, 2] 10",
        Some("['a', 'lo', 'hi', 'v', 'VE'] [0, 1, 2] 10"),
    ),
    (
        "ann",
        "xs[note('i', 0)]: int = boom('v')",
        "['v', 'VE'] [0, 1, 2] 10",
        Some("['i', 'v', 'VE'] [0, 1, 2] 10"),
    ),
    (
        "unpack",
        "xs[note('i', 0)], note('a', o).p = boom('v')",
        "['v', 'VE'] [0, 1, 2] 10",
        None, // the RHS was already hoisted first before #584
    ),
    // augmented assignment: the TARGET is evaluated first (unchanged by #584 -- a control that the
    // fix did not apply "RHS first" blindly)
    (
        "aug_sub",
        "note('a', xs)[note('i', 0)] += boom('v')",
        "['a', 'i', 'v', 'VE'] [0, 1, 2] 10",
        None,
    ),
    (
        "aug_attr",
        "note('a', o).p += boom('v')",
        "['a', 'v', 'VE'] [0, 1, 2] 10",
        None,
    ),
    (
        "chain",
        "xs[note('i', 0)] = o.p = note('v', 5)",
        "['v', 'i'] [5, 1, 2] 5",
        None,
    ),
];

fn run_node(js: &str, tag: &str) -> String {
    let dir = std::env::temp_dir().join(format!("pyths_584_{}_{}", std::process::id(), tag));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("m.mjs");
    std::fs::write(&path, js).unwrap();
    let out = Command::new("node")
        .arg(&path)
        .output()
        .expect("node must be on PATH");
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        out.status.success(),
        "{tag}: node failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).trim_end().to_string()
}

fn program(stmt: &str) -> String {
    format!(
        "{PRE}try:\n    {stmt}\nexcept ValueError:\n    log.append('VE')\nprint(log, xs, o.p)\n"
    )
}

fn run(src: &str, tag: &str, fault: Option<&str>) -> String {
    test_faults::set_thread(fault);
    let module = pyths_parser::parse(src).expect("parse");
    let js = crate::codegen_inline(&module);
    test_faults::set_thread(None);
    run_node(&js, tag)
}

#[test]
fn spots_match_cpython_order_per_form() {
    for (id, stmt, want, _) in SPOTS {
        assert_eq!(
            run(&program(stmt), id, None),
            *want,
            "#584 SPOT `{id}`: `{stmt}`"
        );
    }
}

#[test]
fn red_control_target_before_rhs_restores_the_prefix_value() {
    for (id, stmt, want, red) in SPOTS {
        let got = run(
            &program(stmt),
            &format!("red_{id}"),
            Some("js_assign_target_before_rhs"),
        );
        match red {
            Some(r) => assert_eq!(
                got, *r,
                "control `{id}` must show the pre-fix target-first order"
            ),
            None => assert_eq!(
                got, *want,
                "control `{id}` is order-insensitive to this fault"
            ),
        }
    }
}

/// `t[i]: T` without a value evaluates `t` and `i` (CPython: LOAD t, LOAD i, no store).
#[test]
fn ann_without_value_evaluates_the_target_parts() {
    let src = program("note('a', xs)[note('i', 0)]: int");
    assert_eq!(run(&src, "ann_nv", None), "['a', 'i'] [0, 1, 2] 10");
    let attr = program("note('a', o).p: int");
    assert_eq!(run(&attr, "ann_nv_attr", None), "['a'] [0, 1, 2] 10");
    // paired control: the pre-fix drop evaluates nothing
    assert_eq!(
        run(&src, "ann_nv_red", Some("js_ann_target_eval_drop")),
        "[] [0, 1, 2] 10"
    );
}

/// UNPACK produces every element before the first store: a target that mutates the unpacked
/// list cannot change a later element (CPython `[2, 1]`; the pre-fix lazy read gave `[1, 1]`).
#[test]
fn unpack_reads_every_element_before_storing() {
    let src = format!("{PRE}zs = [1, 2]\nzs[1], zs[0] = zs\nprint(zs)\n");
    assert_eq!(run(&src, "alias", None), "[2, 1]");
    assert_eq!(
        run(&src, "alias_red", Some("js_assign_target_before_rhs")),
        "[1, 1]"
    );
    // a dict unpacks its KEYS (CPython iterates); the pre-fix element read raised KeyError
    let d = format!("{PRE}zs = [0, 0]\nzs[0], zs[1] = {{'x': 1, 'y': 2}}\nprint(zs)\n");
    assert_eq!(run(&d, "dict", None), "['x', 'y']");
}

/// A chained Name RHS is read ONCE, before any target can rebind it.
#[test]
fn chained_name_rhs_is_read_before_an_unpack_target_rebinds_it() {
    let src = "def run():\n    v = [5]\n    [v] = c = v\n    print(v, c)\nrun()\n";
    assert_eq!(run(src, "chain_rebind", None), "5 [5]");
}

/// The fast path: an inert pair (literal / unguarded name RHS with an inert target) keeps the
/// bare lowering -- no temp in a hot `xs[i] = v` loop.
#[test]
fn inert_stores_keep_the_bare_lowering() {
    for (src, bare) in [
        ("def f(xs, i, v):\n    xs[i] = v\n", "pySetItem(xs, i, v);"),
        ("def f(xs, i):\n    xs[i] = 5\n", "pySetItem(xs, i, 5);"),
        ("def f(xs, i):\n    xs[i] = -1.5\n", "pySetItem(xs, i, "),
        ("def f(o, v):\n    o.p = v\n", "o.p = v;"),
    ] {
        let js = crate::codegen(&pyths_parser::parse(src).unwrap());
        assert!(js.contains(bare), "expected the bare form `{bare}`:\n{js}");
        assert!(!js.contains("$rhs"), "an inert store must not hoist:\n{js}");
    }
    // a non-inert RHS is hoisted ahead of the target
    let js = crate::codegen(&pyths_parser::parse("def f(xs, i, g):\n    xs[i] = g()\n").unwrap());
    let t = js.find("const $rhs").expect("hoisted temp");
    let s = js.find("pySetItem(xs, i, $rhs").expect("store of the temp");
    assert!(t < s, "{js}");
}

/// r1 B1: a chained Name RHS is read ONCE even when a target's STORE runs user code. A property
/// setter / `__setitem__` that rebinds `v` must not change what a later target stores (CPython
/// `1 1 99`; re-reading `v` per target gave `1 99 99`). Only an all-bare-Name chain may re-read.
#[test]
fn chained_name_rhs_is_read_once_when_a_store_runs_user_code() {
    const SETTER: &str = "v = 1
class P:
    def __init__(self):
        self._x = 0
    @property
    def x(self):
        return self._x
    @x.setter
    def x(self, val):
        global v
        v = 99
        self._x = val
def run():
    global v
    v = 1
    p = P()
    xs = [0]
    p.x = xs[0] = v
    print(p._x, xs[0], v)
run()
";
    const SETITEM: &str = "v = 1
class D:
    def __init__(self):
        self.k = 0
    def __setitem__(self, key, val):
        global v
        v = 99
        self.k = val
def run():
    global v
    v = 1
    d = D()
    xs = [0]
    d['k'] = xs[0] = v
    print(d.k, xs[0], v)
run()
";
    for (tag, src) in [("chain_setter", SETTER), ("chain_setitem", SETITEM)] {
        assert_eq!(run(src, tag, None), "1 1 99", "#584 r1 B1 `{tag}`");
        assert_eq!(
            run(
                src,
                &format!("{tag}_red"),
                Some("js_assign_target_before_rhs")
            ),
            "1 99 99",
            "control `{tag}` must show the per-target re-read"
        );
    }
    // all-bare-Name chains keep the inline re-read (no temp)
    let js = crate::codegen(
        &pyths_parser::parse("def f(v):\n    a = b = v\n    return a + b\n").unwrap(),
    );
    assert!(
        !js.contains("$chain_"),
        "a bare-Name chain must not hoist:\n{js}"
    );
}

/// r1 B2: a lambda's DEFAULTS are evaluated when it is created, so a lambda with defaults is not
/// inert: `xs[note('i', 0)] = lambda x=g(): x` runs `g` before the index (CPython `['g', 'i']`).
#[test]
fn lambda_defaults_are_evaluated_before_the_target() {
    let src = "log = []
def note(t, v):
    log.append(t)
    return v
def g():
    log.append('g')
    return 1
xs = [0]
def run():
    xs[note('i', 0)] = lambda x=g(): x
    print(log, xs[0]())
run()
";
    assert_eq!(run(src, "lambda_default", None), "['g', 'i'] 1");
    assert_eq!(
        run(
            src,
            "lambda_default_red",
            Some("js_assign_target_before_rhs")
        ),
        "['i', 'g'] 1"
    );
    // a lambda WITHOUT defaults is still inert: no temp
    let js =
        crate::codegen(&pyths_parser::parse("def f(xs, i):\n    xs[i] = lambda y: y\n").unwrap());
    assert!(
        !js.contains("$rhs"),
        "a default-free lambda must not hoist:\n{js}"
    );
}

/// r1 S3, lifted by #592: a subscript / attribute store directly in a class body runs at
/// class-definition time, in body order, against the class namespace (CPython
/// `codegen_class_body`), with the #584 evaluation order (value first; an annotation-only subscript
/// evaluates its receiver and index, `codegen_annassign` / `check_ann_subscr`). Expected outputs are
/// CPython 3.14's. Control `n592_class_body_in_class`: main's lowering -- the compile-time
/// refusal, never a load-time SyntaxError.
#[test]
fn class_body_store_target_runs_at_class_definition_time() {
    for (tag, stmt, want) in [
        ("ann", "xs[note('i', 0)]: int", "['i'] [0, 1, 2] 10"),
        ("sub", "xs[0] = 5", "[] [5, 1, 2] 10"),
        ("attr", "o.p = 1", "[] [0, 1, 2] 1"),
        ("aug", "xs[0] += 1", "[] [1, 1, 2] 10"),
        ("unpack", "a, xs[0] = 1, 2", "[] [2, 1, 2] 10"),
        (
            "order",
            "xs[note('i', 0)] = boom('v')",
            "['v', 'VE'] [0, 1, 2] 10",
        ),
    ] {
        let src = format!(
            "{PRE}try:\n    class C:\n        k = 1\n        {stmt}\nexcept ValueError:\n    log.append('VE')\nprint(log, xs, o.p)\n"
        );
        let module = pyths_parser::parse(&src).expect("parse");
        let out = crate::codegen_certified(&module, &crate::CodegenOptions::default());
        assert!(out.errors.is_empty(), "`{tag}`: {:?}", out.errors);
        assert_eq!(run(&src, &format!("cls_{tag}"), None), want, "`{tag}`");
        // control: main's lowering refuses it at compile time (loud, never a SyntaxError)
        test_faults::set_thread(Some("n592_class_body_in_class"));
        let out = crate::codegen_certified(&module, &crate::CodegenOptions::default());
        test_faults::set_thread(None);
        assert!(
            out.errors
                .iter()
                .any(|e| e.contains("class-definition time") && !e.contains("  ")),
            "`{tag}` control must refuse (one-line diagnostic): {:?}",
            out.errors
        );
    }
    // the supported class-body forms still compile clean
    let ok = format!("{PRE}class C:\n    n: int\n    m: str = 'a'\n    k = 1\nprint(C.k, C.m)\n");
    let module = pyths_parser::parse(&ok).expect("parse");
    let out = crate::codegen_certified(&module, &crate::CodegenOptions::default());
    assert!(out.errors.is_empty(), "{:?}", out.errors);
    assert_eq!(run(&ok, "cls_ok", None), "1 a");
}
