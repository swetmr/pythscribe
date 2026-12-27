//! #490/#483/#492/#513 + the codex r5 closing-review build requirements
//! (BG-1, BG-2): the ONE argument-binding authority, exercised through the
//! INLINE (`pyths run`) path — compile with `codegen_inline`, materialize the
//! runtime package, run under node. Every case below was RED on the pre-fix
//! code (see review/2026-09-28-negative-controls-490.md); the expected values
//! are CPython 3.14's.

use std::process::Command;

fn run(source: &str, name: &str) -> String {
    let module = pyths_parser::parse(source).expect("parse failed");
    let js = pyths_codegen_js::codegen_inline(&module);
    let dir = std::env::temp_dir().join(format!("pyths_argbind_{}_{}", name, std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    pyths_runtime::materialize_runtime_package(&dir).expect("materialize runtime");
    let path = dir.join(format!("{name}.mjs"));
    std::fs::write(&path, &js).unwrap();
    let out = Command::new("node").arg(&path).output().expect("node");
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        out.status.success(),
        "node failed on {name}:\n{}\n--- JS ---\n{js}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).replace("\r\n", "\n")
}

const KIND: &str = "def _kind(f):\n    try:\n        return repr(f())\n    except BaseException as e:\n        return type(e).__name__\n";

#[test]
fn bg1_signature_comes_from_the_mro_selected_initializer() {
    let src = format!(
        "{KIND}class A:\n    def __init__(self, x=1, y=2): self.out = [x, y]\n\
         class B(A): pass\n\
         class C(A):\n    def __init__(self, y=3, x=4): self.out = [x, y]\n\
         class D(B, C): pass\n\
         print(D(x=5).out)\n\
         class A2:\n    def __init__(self, **kw): pass\n\
         class B2(A2):\n    def __init__(self, x=1): self.x = x\n\
         print(_kind(lambda: B2(foo=2).x))\n\
         class E0: pass\n\
         print(_kind(lambda: E0(x=1)))\n"
    );
    // CPython: [5, 3] / TypeError / TypeError (pre-fix: [4, 5]-class wrong
    // binding, the inherited **kw flag swallowing foo, E0 constructing).
    assert_eq!(run(&src, "bg1"), "[5, 3]\nTypeError\nTypeError\n");
}

#[test]
fn bg2_escaping_stdlib_callables_carry_the_gate() {
    let src = format!(
        "{KIND}import operator\nfrom operator import itemgetter, attrgetter\n\
         from functools import lru_cache\nimport itertools\n\
         print(_kind(lambda: itemgetter('x')(x=2)))\n\
         print(_kind(lambda: attrgetter('real')(obj=1)))\n\
         print(_kind(lambda: lru_cache()(operator.truth)(a=False)))\n\
         print([itemgetter(1)([1, 2]), lru_cache()(operator.add)(1, 2)])\n\
         f = itertools.combinations\n\
         print(_kind(lambda: f([1, 2, 3], r=2)))\n"
    );
    // The last row: a stamped stdlib callable with no bound signature is
    // LOUD (NotImplementedError, #513) instead of hanging / binding the
    // keyword bag positionally.
    assert_eq!(
        run(&src, "bg2"),
        "TypeError\nTypeError\nTypeError\n[2, 3]\nNotImplementedError\n"
    );
}

#[test]
fn issue_492_optional_calls_bind_keywords() {
    let src = "def h(a, b=0):\n    return [a, b]\n\
               class O:\n    def m(self, k=0):\n        return ['m', k]\n\
               g = h\no = O()\nn = None\n\
               print(g?.(1, b=2))\nprint(o?.m(k=1))\nprint(o.m?.(k=3))\nprint(n?.m(k=1))\n";
    // Pre-fix: [1, {'b': 2}] / ['m', {'k': 1}] / ['m', {'k': 3}].
    assert_eq!(run(src, "opt492"), "[1, 2]\n['m', 1]\n['m', 3]\nNone\n");
}

#[test]
fn issue_552_stdlib_keywords_bind_not_drop() {
    let src = "import re\n\
               print(re.sub('a', 'b', 'aaa', count=1))\n\
               print(re.split(',', 'a,b,c', maxsplit=1))\n\
               print(getattr(re.compile('a'), 'sub')('b', 'aaa', count=1))\n";
    assert_eq!(run(src, "kw552"), "baa\n['a', 'b,c']\nbaa\n");
}
