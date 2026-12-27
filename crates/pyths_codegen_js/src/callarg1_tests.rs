//! #793 (a positional-only parameter is bound by position only) and #792 (`callee?.(..)` tests its callee): what the
//! compiled program prints, against CPython 3.14.7's values for the same program (`f?.(x)` read as
//! `None if (t := f) is None else t(x)`), and the fault controls that restore each defect.

use crate::test_faults;
use std::process::Command;

fn run(src: &str, name: &str, fault: Option<&str>) -> Vec<String> {
    let module = pyths_parser::parse(src).expect("parse");
    test_faults::set_thread(fault);
    let js = crate::codegen_inline(&module);
    test_faults::set_thread(None);
    let dir = std::env::temp_dir().join(format!("pyths_callarg1_{name}_{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    pyths_runtime::materialize_runtime_package(&dir).expect("materialize runtime");
    let path = dir.join("p.mjs");
    std::fs::write(&path, &js).unwrap();
    let out = Command::new("node").arg(&path).output().expect("node");
    std::fs::remove_dir_all(&dir).unwrap();
    assert!(
        fault.is_some() || out.status.success(),
        "{}\n{js}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .map(str::to_string)
        .collect()
}

const POS_ONLY: &str = "\
def show(t):
    try:
        print(t())
    except TypeError as e:
        print('TypeError:', e)
def f(a, /):
    return a
def g(a, /, **kw):
    return a, kw
def h(a, b=2, /, c=3, *, k=4):
    return a, b, c, k
class C:
    def m(self, a, /, b=0):
        return a, b
    def s(self, /, x, **kw):
        return x, kw
    def __init__(self, v=1, /):
        self.v = v
lam = lambda a, /, b=2, *, k=3: (a, b, k)
o = C()
bound = o.m
show(lambda: f(1))
show(lambda: f(a=1))
show(lambda: f(**{'a': 1}))
show(lambda: g(1, a=2))
show(lambda: h(1, c=5, k=6))
show(lambda: h(1, b=5, a=6))
show(lambda: h(1, zz=5))
show(lambda: o.m(1, b=2))
show(lambda: o.m(a=1))
show(lambda: bound(a=1, b=2))
show(lambda: o.s(1, self=2))
show(lambda: o.s(1, y=2))
show(lambda: C(v=2))
show(lambda: C(2).v)
show(lambda: C.m(o, 1, b=5))
show(lambda: C.m(o, a=5))
show(lambda: lam(1, b=3, k=4))
show(lambda: lam(a=1))
show(lambda: f())
";
/// CPython 3.14.7's output of [`POS_ONLY`].
const POS_ONLY_WANT: [&str; 19] = [
    "1",
    "TypeError: f() got some positional-only arguments passed as keyword arguments: 'a'",
    "TypeError: f() got some positional-only arguments passed as keyword arguments: 'a'",
    "(1, {'a': 2})",
    "(1, 2, 5, 6)",
    "TypeError: h() got some positional-only arguments passed as keyword arguments: 'a, b'",
    "TypeError: h() got an unexpected keyword argument 'zz'",
    "(1, 2)",
    "TypeError: C.m() got some positional-only arguments passed as keyword arguments: 'a'",
    "TypeError: C.m() got some positional-only arguments passed as keyword arguments: 'a'",
    "(1, {'self': 2})",
    "(1, {'y': 2})",
    "TypeError: C.__init__() got some positional-only arguments passed as keyword arguments: 'v'",
    "2",
    "(1, 5)",
    "TypeError: C.m() got some positional-only arguments passed as keyword arguments: 'a'",
    "(1, 3, 4)",
    "TypeError: <lambda>() got some positional-only arguments passed as keyword arguments: 'a'",
    "TypeError: f() missing 1 required positional argument: 'a'",
];

/// The lines that differ from CPython; a lambda's name in a message is not compared (it is the JavaScript function's).
fn wrong(got: &[String]) -> Vec<usize> {
    let lam = |s: &str| s.replace("<lambda>()", "function()");
    (0..POS_ONLY_WANT.len())
        .filter(|&i| got.get(i).map(|g| lam(g)) != Some(lam(POS_ONLY_WANT[i])))
        .collect()
}

#[test]
fn a_positional_only_parameter_is_bound_by_position_only() {
    let got = run(POS_ONLY, "posonly", None);
    assert_eq!(wrong(&got), Vec::<usize>::new(), "{got:#?}");
}

#[test]
fn control_without_the_kind_a_keyword_binds_it() {
    let got = run(POS_ONLY, "posonly_red", Some("callarg1_drop_pos_only"));
    assert_eq!(wrong(&got), [1, 2, 3, 5, 8, 9, 12, 15, 17], "{got:#?}");
}

const OPTIONAL: &str = "\
n = 0
def arg(x):
    global n
    n += 1
    return x
class K:
    def __init__(self, a=0):
        self.a = a
    def __repr__(self):
        return f'K({self.a})'
class Call:
    def __call__(self, a=0, b=0):
        return a, b
def two(a, b=0):
    return a, b
def make(v):
    global n
    n += 1
    return v
class H:
    pass
o = H()
o.k = K
o.c = Call()
o.none = None
no = None
num = 5
alias = K
inst = Call()
def param(cb):
    return cb?.(arg(1), b=arg(2)), cb?.(arg(3))
def dflt(cb=None):
    return cb?.(arg(1))
print(no?.(arg(1)), no?.(b=arg(1)), n)
print(alias?.(1), alias?.(a=2), K?.(3))
print(inst?.(1), inst?.(1, b=2), o.k?.(4), o.c?.(5, b=6), o.none?.(arg(1)), n)
print(param(None), param(two), param(inst), n)
print(dflt(), dflt(two), n)
print(make(None)?.(arg(1)), n, make(two)?.(arg(1)), n)
print([no, two][0]?.(1), [no, two][1]?.(1))
try:
    num?.(1)
except TypeError as e:
    print(e)
print(no?.() is None, (no?.(1) or 7))
";
/// The callee is an attribute at the end of a chain, or has the name of a builtin type's method.
const OPTIONAL_CHAIN: &str = "\
n = 0
def arg(x):
    global n
    n += 1
    return x
class K:
    def __init__(self, a=0):
        self.a = a
    def __repr__(self):
        return f'K({self.a})'
class Call:
    def __call__(self, a=0, b=0):
        return a, b
class In:
    def __init__(self):
        self.k = K
        self.c = Call()
        self.none = None
        self.format = None
        self.index = Call()
        self.get = K
    @property
    def fn(self):
        global n
        n += 1
        return lambda v=5: ('fn', v)
class Out:
    def __init__(self):
        self.i = In()
        self.none = None
    def make(self, x=0):
        arg(x)
        return self.i
o = Out()
no = None
def same(x):
    return x
print(o?.i.k?.(1), o?.i.k?.(a=2), o?.i.c?.(3), o?.i.c?.(3, b=4), n)
print(o?.i.none?.(arg(1)), no?.i.k?.(arg(1)), o?.none?.i.k?.(b=arg(1)), n)
print(o?.i.fn?.(1), n, o?.i.fn?.(v=2), n)
print(o?.make(1).k?.(5), n, o.make?.(1).k?.(6), n, o.none?.(arg(1)).k?.(arg(1)), n)
print(same(o.i).format?.(arg(1)), same(o.i).index?.(1, b=2), same(o.i).get?.(7), n)
print(same('a-b').split?.('-'), same([3, 1]).index?.(1), same({'a': 1}).get?.('z', 9), same('{}').format?.(4))
try:
    print(same(o)?.none.k?.(1))
except AttributeError as e:
    print(e)
";
const OPTIONAL_CHAIN_WANT: [&str; 7] = [
    "K(1) K(2) (3, 0) (3, 4) 0",
    "None None None 0",
    "('fn', 1) 1 ('fn', 2) 2",
    "K(5) 3 K(6) 4 None 4",
    "None (1, 2) K(7) 4",
    "['a', 'b'] 1 9 4",
    "'NoneType' object has no attribute 'k'",
];

const OPTIONAL_WANT: [&str; 9] = [
    "None None 0",
    "K(1) K(2) K(3)",
    "(1, 0) (1, 2) K(4) (5, 6) None 0",
    "(None, None) ((1, 2), (3, 0)) ((1, 2), (3, 0)) 6",
    "None (1, 0) 7",
    "None 8 (1, 0) 10",
    "None (1, 0)",
    "'int' object is not callable",
    "True 7",
];

#[test]
fn an_optional_call_tests_its_callee_once_whatever_it_is() {
    assert_eq!(run(OPTIONAL, "opt", None), OPTIONAL_WANT);
    assert_eq!(run(OPTIONAL_CHAIN, "optchain", None), OPTIONAL_CHAIN_WANT);
}

#[test]
fn control_the_optional_call_left_to_the_call_arms() {
    assert_ne!(
        run(OPTIONAL, "opt_red", Some("callarg1_optional_arms")),
        OPTIONAL_WANT
    );
    assert_ne!(
        run(
            OPTIONAL_CHAIN,
            "optchain_red",
            Some("callarg1_optional_arms")
        ),
        OPTIONAL_CHAIN_WANT
    );
}

fn js(src: &str) -> String {
    crate::codegen(&pyths_parser::parse(src).expect("parse"))
}

/// A signature without a positional-only parameter, and a call without `?.(`, are emitted as before: neither names a
/// helper of the new forms.
#[test]
fn a_module_without_the_forms_names_no_new_helper() {
    let out = js(
        "def f(a, b=1, *c, k=2, **kw):\n    return a\ng = lambda a, *, k=1: a\nclass C:\n    \
                  def m(self, a):\n        return a\nprint(f(1, k=2), g(1), C().m(a=1))\n",
    );
    for h in ["__pyPosOnly", "__pyFnMetaPos", "__pyOpt", "__pyKwReq"] {
        assert!(!out.contains(h), "{h}:\n{out}");
    }
}

/// In a component a prop is tested once, wherever the call stands: a statement, an expression, a child.
#[test]
fn a_component_prop_is_tested_where_it_is_called() {
    let out = js(
        "from pyths.react import component\n@component\ndef App(on_close, Item):\n    on_close?.(1)\n    \
         return div(on_close?.(2), Item?.(x=1))\n",
    );
    assert_eq!(out.matches("__pyOpt(on_close)?.(").count(), 2, "{out}");
    assert!(
        out.contains("(Item == null ? undefined : createElement(Item, {x: 1}))"),
        "{out}"
    );
}

/// A program run in a directory with a `react` whose elements print as `<tag size>kids</>`; `None` prints as `None`.
fn run_react(src: &str, name: &str, fault: Option<&str>) -> String {
    let module = pyths_parser::parse(src).expect("parse");
    test_faults::set_thread(fault);
    let js = crate::codegen(&module);
    test_faults::set_thread(None);
    let dir = std::env::temp_dir().join(format!("pyths_callarg1_{name}_{}", std::process::id()));
    std::fs::create_dir_all(dir.join("node_modules/react")).unwrap();
    pyths_runtime::materialize_runtime_package(&dir).expect("materialize runtime");
    std::fs::write(
        dir.join("node_modules/react/package.json"),
        "{\"name\":\"react\",\"type\":\"module\",\"main\":\"index.js\"}",
    )
    .unwrap();
    std::fs::write(
        dir.join("node_modules/react/index.js"),
        "export const Fragment = \"frag\", useState = (v) => [v, () => {}];\n\
         export const createElement = (t, p, ...k) =>\n  \
         `<${typeof t === \"function\" ? \"fn:\" + t.name : t}${p?.size ?? \"\"}>${k.map((x) => x ?? \"None\").join(\"\")}</>`;\n",
    )
    .unwrap();
    let path = dir.join("p.mjs");
    std::fs::write(&path, &js).unwrap();
    let out = Command::new("node").arg(&path).output().expect("node");
    std::fs::remove_dir_all(&dir).unwrap();
    String::from_utf8_lossy(if out.status.success() {
        &out.stdout
    } else {
        &out.stderr
    })
    .into_owned()
}

/// The arms of a component that make an element or a host object, each with a callee that is `None` and one that is not.
const ELEMENTS: &str = "\
from pyths.react import component
n = 0
def arg(x):
    global n
    n += 1
    return x
class Slots:
    def __init__(self, v):
        self.Icon = v
        self.o = self
class Prop:
    def __init__(self, v):
        self.v = v
    @property
    def Icon(self):
        arg(0)
        return self.v
@component
def Ic(size=0):
    return None
no = Slots(None)
No = no
yes = Slots(Ic)
Yes = yes
PNo = Prop(None)
PYes = Prop(Ic)
class Hook:
    def __init__(self, v):
        self.v = v
    def __getattr__(self, name):
        return self.v
HNo = Hook(None)
HYes = Hook(Ic)
URL = None
Tag = None
Tag2 = Ic
@component
def Show(size=0):
    print(no.Icon?.(size=arg(16)), No.Icon?.(size=arg(16)), no.o.Icon?.(arg('x')), No.o.Icon?.(arg('x')), n)
    print(yes.Icon?.(size=16), yes.Icon(size=16), Yes.Icon?.(size=16), Yes.Icon(size=16), Yes.o.Icon?.('x'))
    print(PNo.Icon?.(size=arg(1)), n, PYes.Icon?.(size=1), n)
    no.Icon?.(arg(1))
    print(div(no.Icon?.(), Yes.Icon?.()), (No.Icon?.(), 1)[0], n)
    print(Tag?.(size=arg(1))(arg('x')), Tag2?.(size=1)('x'), n)
    print(HNo.Icon?.(size=arg(1)), HYes.Icon?.(size=1), n)
    print(URL?.(arg('a')), Date?.(0).getTime(), RegExp?.('a').source, n)
Show()
";
#[test]
fn an_element_or_a_host_object_in_a_component_tests_its_callee() {
    let got = run_react(ELEMENTS, "el", None);
    assert_eq!(
        got.lines().collect::<Vec<_>>(),
        [
            "None None None None 0",
            "<yes.Icon16></> <yes.Icon16></> <fn:Ic16></> <fn:Ic16></> <fn:Ic>x</>",
            "None 1 <fn:Ic1></> 2",
            "<div>None<fn:Ic></></> None 2",
            "None <fn:Ic1>x</> 2",
            "None <fn:Ic1></> 2",
            "None 0 a 2",
        ]
    );
}

#[test]
fn control_the_element_arms_without_the_test() {
    let red = Some("callarg1_optional_element");
    let got = run_react(ELEMENTS, "el_red", red);
    assert!(got.contains("SyntaxError"), "`new Date?.(` loads: {got}");
    let no_host = ELEMENTS.replace(", Date?.(0).getTime(), RegExp?.('a').source", "");
    let got = run_react(&no_host.replace("URL?.(arg('a'))", "1"), "el_red2", red);
    assert_ne!(got.lines().next(), Some("None None None None 0"), "{got}");
}

/// `recv.sort?.(cmp)` is JavaScript's `sort` with a comparator, as `recv.sort(cmp)` is; a count of arguments the builtin
/// method never takes is still CPython's `TypeError`.
const TWINS: &str = "\
def same(x):
    return x
def down(a, b):
    return b - a
xs = [1, 3, 2]
xs.sort?.(down)
ys = [1, 3, 2]
same(ys).sort?.(down)
same(ys)?.sort?.(down)
zs = [1, 3, 2]
same(zs).sort?.()
ws = [1, 3, 2]
same(ws).sort?.(reverse=True)
print(xs, ys, zs, ws)
for f in (lambda: same([1]).insert?.(1), lambda: same([1]).insert(1), lambda: same('ab').count?.()):
    try:
        print(f())
    except TypeError as e:
        print('TypeError:', e)
";
const TWINS_WANT: [&str; 4] = [
    "[3, 2, 1] [3, 2, 1] [1, 2, 3] [3, 2, 1]",
    "TypeError: insert expected 2 arguments, got 1",
    "TypeError: insert expected 2 arguments, got 1",
    "TypeError: count expected at least 1 argument, got 0",
];

#[test]
fn a_method_of_a_builtin_type_is_the_one_the_plain_call_uses() {
    assert_eq!(run(TWINS, "twin", None), TWINS_WANT);
}

#[test]
fn control_the_runtime_method_whatever_the_plain_call_uses() {
    let got = run(TWINS, "twin_red", Some("callarg1_optional_twin"));
    assert_ne!(got.first().map(String::as_str), Some(TWINS_WANT[0]));
}

/// A module with a React import: a keyword call without a required keyword-only argument is CPython's `TypeError`; a
/// module without such a parameter names no helper.
const REQUIRED: &str = "\
from pyths.react import use_state
def show(t):
    try:
        print(t())
    except TypeError as e:
        print('TypeError:', e)
def full(a, b=1, *, c, d=2, **kw):
    return a, b, c, d, sorted(kw)
def two(*, x, y, z=0):
    return x, y, z
class C:
    def m(self, a, *, k):
        return a, k
lam = lambda a, *, k, j=1: (a, k, j)
show(lambda: full(10, d=50))
show(lambda: full(a=50, b=51))
show(lambda: full(1, c=2, e=3))
show(lambda: full(b=1, d=2))
show(lambda: full(1, zz=2))
show(lambda: two(z=1))
show(lambda: two(x=1, y=2))
show(lambda: C().m(1, k=2))
show(lambda: C().m(a=1))
show(lambda: C.m(C(), a=1))
show(lambda: lam(1, j=2))
show(lambda: lam(a=1, k=2))
";
const REQUIRED_WANT: [&str; 12] = [
    "TypeError: full() missing 1 required keyword-only argument: 'c'",
    "TypeError: full() missing 1 required keyword-only argument: 'c'",
    "(1, 1, 2, 2, ['e'])",
    "TypeError: full() missing 1 required positional argument: 'a'",
    "TypeError: full() missing 1 required keyword-only argument: 'c'",
    "TypeError: two() missing 2 required keyword-only arguments: 'x' and 'y'",
    "(1, 2, 0)",
    "(1, 2)",
    "TypeError: C.m() missing 1 required keyword-only argument: 'k'",
    "TypeError: C.m() missing 1 required keyword-only argument: 'k'",
    "TypeError: lam() missing 1 required keyword-only argument: 'k'",
    "(1, 2, 1)",
];

#[test]
fn a_react_module_requires_its_keyword_only_arguments() {
    let got = run_react(REQUIRED, "kwreq", None);
    // (a lambda's name in a message is the JavaScript function's)
    let got: Vec<String> = got
        .lines()
        .map(|l| l.replace("function()", "lam()"))
        .collect();
    assert_eq!(got, REQUIRED_WANT);
    let out = js("from pyths.react import use_state\ndef f(a, *, b=1, **kw):\n    return a\nprint(f(1, b=2), f(1))\n");
    assert!(!out.contains("__pyKwReq"), "{out}");
}

#[test]
fn control_the_required_names_not_written() {
    let got = run_react(REQUIRED, "kwreq_red", Some("callarg1_kwonly_required"));
    let wrong = (0..12)
        .filter(|&i| got.lines().nth(i) != Some(REQUIRED_WANT[i]))
        .count();
    assert!(wrong >= 5, "{got}");
}

/// A name no scope binds is the host's: the native optional call stays.
#[test]
fn an_unbound_name_keeps_the_native_optional_call() {
    let out = js("gtag?.('event', 1)\n");
    assert!(out.contains("gtag?.(\"event\", 1)"), "{out}");
}
