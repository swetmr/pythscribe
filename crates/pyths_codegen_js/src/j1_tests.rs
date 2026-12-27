//! J1 -- #598 (every default is evaluated ONCE, at def time, in the defining scope) and #503 (a
//! `@classmethod` receiver is an ordinary local). SPOTs through the shipped inline-runtime lowering
//! (`codegen_inline`, the `pyths run` path) under node, compared with CPython 3.14.7 stdout pinned
//! below (generated with `python3.14` from the same source), plus the paired RED controls: each
//! `test_faults` fault restores its pre-fix lowering and must reproduce the pre-fix value (or the
//! pre-fix load failure) on exactly its SPOTs. The differential rows are
//! `tests/differential/corpus.d/j1_def_defaults.json` / `j1_cls_receiver.json`.

use crate::test_faults;
use std::process::Command;

/// Run `js` under node: `Ok(stdout)` or `Err(stderr)` (a load/run failure).
fn run_node(js: &str, tag: &str) -> Result<String, String> {
    let dir = std::env::temp_dir().join(format!("pyths_j1_{}_{}", std::process::id(), tag));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("m.mjs");
    std::fs::write(&path, js).unwrap();
    let out = Command::new("node")
        .arg(&path)
        .output()
        .expect("node must be on PATH");
    let _ = std::fs::remove_dir_all(&dir);
    if out.status.success() {
        Ok(String::from_utf8_lossy(&out.stdout).trim_end().to_string())
    } else {
        Err(String::from_utf8_lossy(&out.stderr).to_string())
    }
}

fn compile(src: &str, fault: Option<&str>) -> String {
    test_faults::set_thread(fault);
    let module = pyths_parser::parse(src).expect("parse");
    let js = crate::codegen_inline(&module);
    test_faults::set_thread(None);
    js
}

fn run(src: &str, tag: &str, fault: Option<&str>) -> Result<String, String> {
    run_node(&compile(src, fault), tag)
}

// ---- #598 -----------------------------------------------------------------------------------

/// The #598 issue witness: a keyword-only default after `*args`.
const KWONLY: &str = "calls = []
def g():
    calls.append(1); return len(calls)
def f(*args, k=g()):
    return k
print(f(), f(), calls)
";

/// The #598 second witness: a mutable keyword-only default is SHARED by every call.
const KWONLY_MUTABLE: &str = "def h(*, k=[]):
    k.append(1)
    return len(k)
print(h(), h())
";

/// Method defaults: evaluated once, in body order, in the CLASS scope (`k=z`).
const METHOD: &str = "log = []
def g(t):
    log.append(t); return [len(log)]
class D:
    z = 3
    def m(self, a=g(\"m_a\"), *, k=z, j=g(\"m_j\")):
        a.append(0)
        return [len(a), k, j]
print(log, D().m(), D().m(), log)
";

/// A lambda inside a def's default (and a lambda's default) resolves ITS OWN parameter, never the
/// enclosing def's hoisted const of the same name (main: `[[1], [1]]`).
const LAMBDA_IN_DEFAULT: &str = "def f(a=[1], b=lambda a=2: a):
    return [a, b()]
g = lambda a=[1], b=(lambda a=3: a): [a, b()]
print(f(), g())
";

#[test]
fn spots_598_defaults_evaluate_once_at_def_time() {
    assert_eq!(run(KWONLY, "kw", None).unwrap(), "1 1 [1]");
    assert_eq!(run(KWONLY_MUTABLE, "kwm", None).unwrap(), "1 2");
    assert_eq!(
        run(METHOD, "meth", None).unwrap(),
        "['m_a', 'm_j'] [2, 3, [2]] [3, 3, [2]] ['m_a', 'm_j']"
    );
    assert_eq!(
        run(LAMBDA_IN_DEFAULT, "lam", None).unwrap(),
        "[[1], 2] [[1], 3]"
    );
}

#[test]
fn red_control_kwonly_default_per_call_restores_the_prefix_values() {
    let f = Some("j1_kwonly_default_per_call");
    assert_eq!(run(KWONLY, "kw_red", f).unwrap(), "2 3 [1, 1, 1]");
    assert_eq!(run(KWONLY_MUTABLE, "kwm_red", f).unwrap(), "1 1");
}

#[test]
fn red_control_method_default_per_call_restores_the_prefix_failure() {
    // pre-fix: the method's defaults are bare JS default params, so `k=z` reads an unbound `z`.
    let err = run(METHOD, "meth_red", Some("j1_method_default_per_call")).unwrap_err();
    assert!(err.contains("ReferenceError") && err.contains("z"), "{err}");
    // and without the class-scope name, the per-call re-evaluation is visible as a value.
    let src = METHOD.replace(", *, k=z,", ", *, k=3,");
    assert_eq!(
        run(&src, "meth_ok", None).unwrap(),
        "['m_a', 'm_j'] [2, 3, [2]] [3, 3, [2]] ['m_a', 'm_j']"
    );
    assert_eq!(
        run(&src, "meth_red2", Some("j1_method_default_per_call")).unwrap(),
        // = main 66d76d3 (`pyths run`): `g` runs on every call, `a` is a fresh list each time
        "['m_a', 'm_j', 'm_a', 'm_j'] [2, 3, [2]] [2, 3, [4]] ['m_a', 'm_j', 'm_a', 'm_j']"
    );
}

/// The one-authority shape: the keyword channel passes the def-time const, and a method's
/// default const is declared post-class (after the class attribute it reads).
#[test]
fn emission_kwonly_and_method_defaults_reference_the_deftime_const() {
    let js = compile(KWONLY, None);
    assert!(js.contains("const $def0_k = g();"), "{js}");
    assert!(
        js.contains("__pyKwPop($kwonly1, \"k\", \"f\", $def0_k)"),
        "{js}"
    );
    let js = compile(METHOD, None);
    let attr = js
        .find("__pyClassAttr($cls_0, \"z\", 3);")
        .expect("class attr");
    let def_k = js
        .find("= $cls_0.z;")
        .expect("k default reads the class attribute");
    assert!(
        attr < def_k,
        "the default is evaluated after `z = 3` in body order:\n{js}"
    );
    // a constant-literal method default keeps the bare JS default (no const, WB-14 rule)
    let js = compile(
        "class C:\n    def m(self, a=1, *, b=None):\n        return [a, b]\nprint(C().m())\n",
        None,
    );
    assert!(js.contains("m(a = 1, ...$pykwrest)"), "{js}");
    assert!(!js.contains("$def"), "{js}");
}

// ---- #503 -----------------------------------------------------------------------------------

const RECEIVER: &str = "class C:
    @classmethod
    def f(cls, v):
        match v:
            case [1, cls]:
                pass
        return cls
    @classmethod
    def g(klass, v):
        for klass in v:
            pass
        return klass
    @classmethod
    def h(cls, v):
        cls = str
        return cls(v)
    @classmethod
    def make(cls, v):
        return cls.__name__ + str(v)
print(C.f([1, 8]), C.g([4, 5]), C.h(42), C.make(1))
";

#[test]
fn spots_503_classmethod_receiver_is_an_ordinary_local() {
    assert_eq!(run(RECEIVER, "recv", None).unwrap(), "8 5 42 C1");
}

#[test]
fn red_control_cls_receiver_const_restores_the_prefix_values() {
    let f = Some("j1_cls_receiver_const");
    // the match capture alone: the pre-fix SILENT value (the class leaks through)
    let only_match = "class C:
    @classmethod
    def f(cls, v):
        match v:
            case [1, cls]:
                pass
        return cls
print(C.f([1, 8]))
";
    assert_eq!(run(only_match, "recv_m", None).unwrap(), "8");
    // (the leaked value is the class; its repr is CPython's since jsc1 R1, `<class '__main__.C'>`).
    // sweep2c R3.8: a capture read after its case is hoisted, so under the fault (the receiver kept
    // outside the param set) the hoist redeclares the `const` alias and the module fails to load
    // instead: the control is RED either way (never the fixed `8`).
    let red = run(only_match, "recv_m_red", f);
    assert!(
        matches!(&red, Ok(v) if v == "<class '__main__.C'>")
            || matches!(&red, Err(e) if e.contains("SyntaxError")),
        "{red:?}"
    );
    // every other binder: the pre-fix redeclaration fails to load
    let err = run(RECEIVER, "recv_red", f).unwrap_err();
    assert!(err.contains("SyntaxError"), "{err}");
}

/// The producer-side controls: the pre-fix `emit_func_def` (a `self`/`cls`-named param of a plain
/// function is not hoisted) and the pre-fix lambda (clone-and-extend the enclosing map).
#[test]
fn red_control_hoist_map_prefix_restores_the_prefix_values() {
    let f = Some("j1_hoist_map_prefix");
    // = main 66d76d3: the lambda's `a` resolves to the enclosing def's `$def_a` const
    assert_eq!(
        run(LAMBDA_IN_DEFAULT, "lam_red", f).unwrap(),
        "[[1], [1]] [[1], 3]"
    );
    let selfcls = "log = []
def g(t):
    log.append(t)
    return []
def f(self=g('s'), cls=g('c')):
    self.append(0)
    cls.append(0)
    return [len(self), len(cls)]
print(f(), f(), log)
";
    assert_eq!(
        run(selfcls, "selfcls", None).unwrap(),
        "[1, 1] [2, 2] ['s', 'c']"
    );
    assert_eq!(
        run(selfcls, "selfcls_red", f).unwrap(),
        "[1, 1] [1, 1] ['s', 'c', 's', 'c']"
    );
}

// ---- J1 round 2 (Codex r1): the class-namespace snapshot, the receiver call, allocating literals ----

/// B2 / B3 / SHOULD-FIX 2: a method's defaults run at ITS position -- its own name is still the
/// module `m`, an earlier staticmethod is callable, an earlier nested class is bound.
const NS_SNAPSHOT: &str = "m = 7
class Outer:
    @staticmethod
    def helper():
        return 5
    def m(self, x=m, k=helper()):
        return [x, k]
    class Inner:
        pass
    def n(self, k=Inner):
        return k is Outer.Inner
print(Outer().m(), Outer().n())
";

/// B1: a lambda / comprehension BODY in a default skips the class scope; a lambda's own default
/// does not.
const NS_NESTED: &str = "z = 100
class C:
    z = 10
    def f(self, k=lambda: z, j=[z for _ in range(1)], a=(lambda a=z: a)):
        return [k(), j, a()]
print(C().f())
";

/// B4: a receiver that MAY have been rebound still constructs on the path that keeps the class.
const RECV_MAYBE: &str = "class C:
    def __init__(self, v=0, w=1):
        self.v = v
        self.w = w
    @classmethod
    def make(cls, v, alt):
        match v:
            case [0, cls]:
                pass
        if alt:
            cls = alt
        r = cls(3, w=9)
        return [r.v, r.w] if isinstance(r, C) else r
print(C.make([], None), C.make([], lambda v, w: [v, w]), isinstance(C.make([0, C], None), list))
";

/// SHOULD-FIX 1: an allocating literal default is the ONE def-time object (keyword-only included).
const ALLOC: &str = "def f(*, k=b'x', j=2j, t=1.0):
    return [k, j, t]
h = lambda k=b'x', j=2j: [k, j]
class C:
    def m(self, k=b'x', *, j=1.0):
        return [k, j]
print([a is b for a, b in zip(f(), f())], [a is b for a, b in zip(h(), h())], [a is b for a, b in zip(C().m(), C().m())])
";

#[test]
fn spots_r2_class_namespace_receiver_and_literals() {
    // CPython 3.14.7 stdout of each source
    assert_eq!(run(NS_SNAPSHOT, "ns", None).unwrap(), "[7, 5] True");
    assert_eq!(run(NS_NESTED, "nsn", None).unwrap(), "[100, [100], 10]");
    assert_eq!(run(RECV_MAYBE, "rmb", None).unwrap(), "[3, 9] [3, 9] True");
    assert_eq!(
        run(ALLOC, "alloc", None).unwrap(),
        "[True, True, True] [True, True] [True, True]"
    );
}

#[test]
fn red_control_class_ns_static_restores_the_round1_model() {
    // round 1: `x=m` captured `Outer.prototype.m`, and the nested class was created after the
    // walk, so `k=Inner` reads an unbound name while the class body runs. (Through r2 the first
    // failure was `helper()` on the not-yet-installed forwarder; since r3 the forwarder is
    // installed at the def's position, so the round-1 model's first failure is the nested class.)
    let err = run(NS_SNAPSHOT, "ns_red", Some("j1_class_ns_static")).unwrap_err();
    assert!(
        err.contains("ReferenceError: Inner is not defined"),
        "{err}"
    );
    let only_own_name =
        "m = 7\nclass C:\n    def m(self, x=m):\n        return x\nprint(C().m() == 7)\n";
    assert_eq!(run(only_own_name, "own", None).unwrap(), "True");
    assert_eq!(
        run(only_own_name, "own_red", Some("j1_class_ns_static")).unwrap(),
        "False"
    );
}

#[test]
fn red_control_class_ns_nested_leak_restores_the_round1_values() {
    assert_eq!(
        run(NS_NESTED, "nsn_red", Some("j1_class_ns_nested_leak")).unwrap(),
        "[10, [10], 10]"
    );
}

#[test]
fn red_control_cls_receiver_bare_call_restores_the_round1_failure() {
    let err = run(RECV_MAYBE, "rmb_red", Some("j1_cls_receiver_bare_call")).unwrap_err();
    assert!(err.contains("cannot be invoked without 'new'"), "{err}");
}

#[test]
fn red_control_alloc_literal_inline_restores_the_per_call_objects() {
    assert_eq!(
        run(ALLOC, "alloc_red", Some("j1_alloc_literal_inline")).unwrap(),
        "[False, False, False] [False, False] [False, False]"
    );
}

/// The receiver keeps the check-once fast path where it is provably unrebound (`new cls(..)`, no
/// per-call dispatch); only a possibly-rebound receiver dispatches (`__pyCall`).
#[test]
fn emission_receiver_fast_path_only_where_unrebound() {
    let js = compile(
        "class C:\n    @classmethod\n    def a(cls):\n        return cls(1)\n    @classmethod\n    def b(klass):\n        return klass(2)\nprint(1)\n",
        None,
    );
    assert!(js.contains("return new cls(1);"), "{js}");
    assert!(js.contains("return new klass(2);"), "{js}");
    // (the user code's call; the inlined runtime's own helpers may spell `__pyCall(cls, ..)`)
    assert!(!js.contains("return __pyCall(cls"), "{js}");
    let js = compile(RECV_MAYBE, None);
    assert!(
        js.contains("__pyCallKw($recv0, $recv1, $recv2))(cls, [3], {w: 9})"),
        "{js}"
    );
    assert!(!js.contains("r = new cls("), "{js}");
}

/// A class-body read of a classmethod / property / user-decorated method object is a compile-time
/// refusal (no compiled representation while the class body runs), never a silent value.
#[test]
fn class_body_read_of_a_decorated_method_object_is_refused() {
    test_faults::set_thread(None);
    let module = pyths_parser::parse(
        "class C:\n    @classmethod\n    def cm(cls):\n        return 1\n    def f(self, k=cm):\n        return k\n",
    )
    .expect("parse");
    let mut cg = crate::JsCodegen::new();
    cg.emit_module(&module);
    let errs = cg.take_errors();
    assert!(
        errs.iter().any(|e| e.contains("reads `cm`, a classmethod")),
        "{errs:?}"
    );
}

// ---- J1 r3: one ordered class-body emission (Codex r2) ----------------------------------------

/// r2 B1 + order: decorator expressions, then defaults, then application, before the next def.
const R3_DECO_ORDER: &str = "log = []
def mk(t):
    log.append('expr:' + t)
    def d(f):
        log.append('apply:' + t)
        return f
    return d
def note(t):
    log.append(t)
    return len(log)
class C:
    @mk('top')
    @mk('bottom')
    def a(self, k=note('default-a')):
        return k
    def b(self, k=len(log)):
        return k
print(C().b(), log)
";

/// r2 B2: a duplicated staticmethod name -- the namespace holds THIS def until the next one.
const R3_DUP_STATIC: &str = "def f():
    return 1
class C:
    @staticmethod
    def f():
        return 'first'
    def g(self, k=f()):
        return k
    @staticmethod
    def f():
        return 'second'
print(C().g(), C.f(), C().f())
";

/// r2 B3: a walrus in a method default binds the CLASS namespace.
const R3_WALRUS: &str = "a = 0
class C:
    def f(self, k=(a := 7)):
        return k
    x = a + 1
print(a, C.a, C.x, C().f())
";

/// r2 B4: a nested `nonlocal cls` that only reads / calls the receiver still constructs.
const R3_NONLOCAL: &str = "class C:
    @classmethod
    def make(cls):
        def inner():
            nonlocal cls
            return cls()
        return inner()
print(isinstance(C.make(), C))
";

/// r2 B5: `f(*a, **g())` through a class-namespace value evaluates `g()` before expanding `a`;
/// the constructor-with-keywords sibling too.
const R3_ORDER: &str = "a = []
def g():
    a.append(7)
    return {}
def f(*args, **kw):
    return list(args)
class K:
    def __init__(self, *args, **kw):
        self.args = list(args)
class C:
    f = f
    x = f(*a, **g())
print(C.x, K(*a, **g()).args)
";

#[test]
fn spots_r3_class_body_runs_in_statement_order() {
    // CPython 3.14.7 stdout of each source
    assert_eq!(
        run(R3_DECO_ORDER, "r3do", None).unwrap(),
        "5 ['expr:top', 'expr:bottom', 'default-a', 'apply:bottom', 'apply:top']"
    );
    assert_eq!(
        run(R3_DUP_STATIC, "r3ds", None).unwrap(),
        "first second second"
    );
    assert_eq!(run(R3_WALRUS, "r3w", None).unwrap(), "0 7 8 7");
    assert_eq!(run(R3_NONLOCAL, "r3nl", None).unwrap(), "True");
    assert_eq!(run(R3_ORDER, "r3o", None).unwrap(), "[7] [7, 7]");
}

#[test]
fn red_control_r3_decorators_after_walk_restores_the_r2_order() {
    assert_eq!(
        run(
            R3_DECO_ORDER,
            "r3do_red",
            Some("j1r3_decorators_after_walk")
        )
        .unwrap(),
        "1 ['default-a', 'expr:bottom', 'apply:bottom', 'expr:top', 'apply:top']"
    );
}

#[test]
fn red_control_r3_duplicate_def_final_slot_restores_the_r2_slot() {
    assert_eq!(
        run(
            R3_DUP_STATIC,
            "r3ds_red",
            Some("j1r3_duplicate_def_final_slot")
        )
        .unwrap(),
        "second second second"
    );
}

#[test]
fn red_control_r3_walrus_module_store_restores_the_r2_store() {
    let out = run(R3_WALRUS, "r3w_red", Some("j1r3_walrus_module_store"));
    assert_ne!(out.as_deref(), Ok("0 7 8 7"), "{out:?}");
}

#[test]
fn red_control_r3_nonlocal_shadows_receiver_restores_the_r2_failure() {
    let err = run(
        R3_NONLOCAL,
        "r3nl_red",
        Some("j1r3_nonlocal_shadows_receiver"),
    )
    .unwrap_err();
    assert!(err.contains("cannot be invoked without 'new'"), "{err}");
}

#[test]
fn red_control_r3_kw_order_positional_first_restores_the_r2_order() {
    assert_eq!(
        run(R3_ORDER, "r3o_red", Some("j1r3_kw_order_positional_first")).unwrap(),
        "[] [7]"
    );
}
