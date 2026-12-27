//! Name-binding SPOTs run through the inline emitter output under node.
//!
//! #631: a module global whose name is a CPython builtin the runtime does not provide. CPython's
//! LOAD_GLOBAL / LOAD_NAME reach the builtin whenever the globals entry is absent, so an unbound
//! read of such a name is never NameError: here it is the loud inclusion-table refusal.

use std::process::Command;

use crate::test_faults;

fn run_node(js: &str, tag: &str) -> (bool, String, String) {
    let dir = std::env::temp_dir().join(format!("pyths_binding_ns_{}_{}", std::process::id(), tag));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("m.mjs");
    std::fs::write(&path, js).unwrap();
    let out = Command::new("node")
        .arg(&path)
        .output()
        .expect("node must be on PATH");
    let _ = std::fs::remove_dir_all(&dir);
    (
        out.status.success(),
        String::from_utf8_lossy(&out.stdout).trim_end().to_string(),
        String::from_utf8_lossy(&out.stderr).to_string(),
    )
}

fn run(src: &str, tag: &str, fault: Option<&str>) -> (bool, String, String) {
    test_faults::set_thread(fault);
    let module = pyths_parser::parse(src).expect("parse");
    let js = crate::codegen_inline(&module);
    test_faults::set_thread(None);
    // (one scratch file per fault: the tests run in parallel and share tags)
    run_node(&js, &format!("{tag}_{}", fault.unwrap_or("none")))
}

/// (tag, program): CPython prints `True` for each (the read reaches the builtin).
const UNBOUND_READS: &[(&str, &str)] = &[
    (
        "cond_false",
        "if False:\n    ExceptionGroup = 1\ntry:\n    print(ExceptionGroup is not None)\nexcept NameError:\n    print('NE')\n",
    ),
    (
        "del_after_bind",
        "ExceptionGroup = 5\ndel ExceptionGroup\ntry:\n    print(ExceptionGroup is not None)\nexcept NameError:\n    print('NE')\n",
    ),
    (
        "global_store_not_run",
        "def g():\n    global ExceptionGroup\n    ExceptionGroup = 3\ntry:\n    print(ExceptionGroup is not None)\nexcept NameError:\n    print('NE')\n",
    ),
    (
        "function_read",
        "def f():\n    try:\n        x = ExceptionGroup\n    except NameError:\n        return 'NE'\n    return x is not None\nif False:\n    ExceptionGroup = 1\nprint(f())\n",
    ),
    (
        "except_as_unbinds",
        "try:\n    raise ValueError(1)\nexcept ValueError as ExceptionGroup:\n    pass\ntry:\n    print(ExceptionGroup is not None)\nexcept NameError:\n    print('NE')\n",
    ),
    (
        "zero_trip_for",
        "for ExceptionGroup in []:\n    pass\ntry:\n    print(ExceptionGroup is not None)\nexcept NameError:\n    print('NE')\n",
    ),
    (
        "memoryview_cond",
        "if False:\n    memoryview = 1\ntry:\n    print(memoryview is not None)\nexcept NameError:\n    print('NE')\n",
    ),
    (
        "except_exception",
        "if False:\n    BaseExceptionGroup = 1\ntry:\n    print(BaseExceptionGroup is not None)\nexcept Exception:\n    print('caught')\n",
    ),
];

/// sweep2c: Codex r2's order-dependent witnesses (CPython output in the comment): a `global` store of
/// an imported callable (`[7]`), a read before a hoisted import (`True`), a read before a class
/// statement (`True`).
const ORDER_WITNESSES: &[(&str, &str)] = &[
    (
        "global_import_callee",
        "def set_value():\n    global ExceptionGroup\n    from json import dumps as ExceptionGroup\nset_value()\nprint(ExceptionGroup([7]))\n",
    ),
    (
        "read_before_import",
        "print(ExceptionGroup is not None)\nfrom math import pi as ExceptionGroup\nprint(ExceptionGroup)\n",
    ),
    (
        "read_before_class",
        "try:\n    print(ExceptionGroup is not None)\nexcept Exception:\n    print('E')\nclass ExceptionGroup:\n    pass\n",
    ),
];

#[test]
fn spots_631_unbound_refused_builtin_read_is_loud() {
    // sweep2c: every program here binds the name in the module namespace: refused at COMPILE time
    // with the LINC:B key (the binding refusal), before any read is lowered
    for (tag, src) in UNBOUND_READS.iter().chain(ORDER_WITNESSES) {
        let errs = compile_errors(src, None);
        assert!(
            errs.iter().any(|e| e.contains("LINC:B:builtins.")),
            "{tag}: expected the compile-time LINC:B refusal, got {errs:?}"
        );
        let (ok, out, _) = run(src, tag, None);
        assert!(
            !ok && out.is_empty(),
            "{tag}: must not run, printed {out:?}"
        );
    }
}

#[test]
fn spots_631_function_local_bindings_keep_the_user_value() {
    // a function-local binding is LOCAL / FREE in every block that reads it (`symtable.c`
    // analyze_name): never the builtin, admitted, CPython's value
    for (tag, src, want) in [
        (
            "local_store",
            "def g():\n    ExceptionGroup = 3\n    return ExceptionGroup\nprint(g())\n",
            "3",
        ),
        (
            "local_cond_true",
            "def g():\n    if True:\n        ExceptionGroup = 4\n    return ExceptionGroup, (lambda: ExceptionGroup)()\nprint(g())\n",
            "(4, 4)",
        ),
        (
            "local_one_trip_for",
            "def g():\n    for memoryview in [6]:\n        pass\n    return [memoryview for _ in range(2)]\nprint(g())\n",
            "[6, 6]",
        ),
        (
            "local_import_callee",
            "def g():\n    ExceptionGroup = len\n    return ExceptionGroup([7])\nprint(g())\n",
            "1",
        ),
        (
            "nonlocal_store",
            "def g():\n    id = 0\n    def h():\n        nonlocal id\n        id = 5\n    h()\n    return id\nprint(g())\n",
            "5",
        ),
    ] {
        let (ok, out, err) = run(src, tag, None);
        assert!(ok && out == want, "{tag}: want {want:?}, got {out:?} {err}");
    }
}

#[test]
fn control_n631_module_rebind_admitted_is_red() {
    // the planted fault admits the module binding again: Codex r2's witnesses compile (their wrong
    // values -- the `new`-constructed `dumps`, the hoisted float -- are the generated rows' control lane)
    let admitted = ORDER_WITNESSES
        .iter()
        .filter(|(_, src)| {
            !compile_errors(src, Some("n631_module_rebind_admitted"))
                .iter()
                .any(|e| e.contains("LINC:B:builtins."))
        })
        .count();
    assert_eq!(admitted, ORDER_WITNESSES.len());
}

#[test]
fn control_n631_refused_builtin_nameerror_is_red() {
    // the round-1 run-time guard is the second line behind the binding refusal: with the binding
    // refusal planted off, the guard still refuses every unbound read; with the guard ALSO lowered to
    // NameError (this fault) the binding refusal answers first, so the rows stay compile-time refusals.
    // Each of the two faults alone leaves every row loud; the guard's own RED is checked here by
    // reading its lowering (the guard call disappears).
    let src = UNBOUND_READS[0].1;
    test_faults::set_thread(Some("n631_module_rebind_admitted"));
    let guarded = crate::codegen_inline(&pyths_parser::parse(src).expect("parse"));
    test_faults::set_thread(None);
    let (ok, out, err) = run(
        src,
        "guard_second_line",
        Some("n631_module_rebind_admitted"),
    );
    assert!(
        !ok && out.is_empty() && err.contains("LINC:B:builtins."),
        "the run-time guard must refuse the unbound read: {out:?} {err}"
    );
    assert!(guarded.contains("LINC:B:builtins.ExceptionGroup"));
    let (_, out, _) = run(
        src,
        "guard_nameerror",
        Some("n631_refused_builtin_nameerror"),
    );
    assert!(
        out.is_empty(),
        "with the binding refusal on, the program never runs"
    );
}

// ---- #663: the `pyths.<module>` spellings are decided on the module key `<module>` ----

fn compile_errors(src: &str, fault: Option<&str>) -> Vec<String> {
    test_faults::set_thread(fault);
    let module = pyths_parser::parse(src).expect("parse");
    let out = crate::codegen_inline_checked(&module);
    test_faults::set_thread(None);
    out.errors
}

/// (program, the key its bare-module twin is refused with)
const PYTHS_SPELLINGS: &[(&str, &str)] = &[
    (
        "from pyths.math import factorial\nprint(factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    (
        "from pyths.math import factorial as f\nprint(f(5))\n",
        "LINC:A:math.factorial",
    ),
    (
        "from pyths.datetime import time\nprint(time)\n",
        "LINC:A:datetime.time",
    ),
    (
        "import pyths.math as m\nprint(m.factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    (
        "import pyths.math\nprint(pyths.math.factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    (
        "import pyths.math\nf = pyths.math.factorial\n",
        "LINC:A:math.factorial",
    ),
    (
        "from pyths import math\nprint(math.factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    (
        "from pyths import math as mm\nprint(mm.factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    ("import pyths.os\n", "LINC:M:-.os"),
    ("import pyths.os as o\n", "LINC:M:-.os"),
    ("from pyths.os import path\n", "LINC:M:-.os"),
    ("from pyths import os\n", "LINC:M:-.os"),
    ("import pyths.os.path\n", "LINC:M:-.os.path"),
];

#[test]
fn spots_663_pyths_spellings_carry_the_bare_key() {
    for (src, key) in PYTHS_SPELLINGS {
        let errs = compile_errors(src, None);
        assert!(
            errs.iter().any(|e| e.starts_with(key)),
            "{src:?}: expected a refusal keyed {key}, got {errs:?}"
        );
        // and the bare twin is refused with the same key
        let bare = src
            .replace("from pyths import ", "import ")
            .replace("pyths.", "");
        let berrs = compile_errors(&bare, None);
        assert!(
            berrs.iter().any(|e| e.starts_with(key)),
            "{bare:?}: the bare twin must carry {key}, got {berrs:?}"
        );
    }
    // admitted names and PythScribe's own modules stay clean
    for src in [
        "from pyths.math import sqrt\nprint(sqrt(4.0))\n",
        "import pyths.math\nprint(pyths.math.sin(1.0))\n",
        "from pyths import json\nprint(json.dumps([1]))\n",
        "from pyths.fetch import fetch_json\n",
        "import pyths.dom as d\n",
    ] {
        assert!(
            compile_errors(src, None).is_empty(),
            "{src:?} must compile clean"
        );
    }
}

#[test]
fn control_n663_pyths_alias_unkeyed_is_red() {
    let missed = PYTHS_SPELLINGS
        .iter()
        .filter(|(src, key)| {
            // (the planted emitter reads `pyths.math` as a plain object, which the link judge rightly
            // sees as the namespace escaping: off for these compilations, which judge the keys only)
            crate::module_sink::CRM_OFF.with(|c| c.set(true));
            let errs = compile_errors(src, Some("n663_pyths_alias_unkeyed"));
            crate::module_sink::CRM_OFF.with(|c| c.set(false));
            !errs.iter().any(|e| e.starts_with(key))
        })
        .count();
    // every spelling escapes the table again except the three whose NAME is registered as a
    // namespace by `stdlib_module_of` (`import pyths.m as a`, `from pyths import m [as a]`),
    // which the planted fault does not reach (those were keyed before this fix), and the five
    // `pyths.os` spellings (`from pyths import os` included) resolving to an unlisted
    // `pyths-runtime/...os` specifier, which the resolver's exit check refuses whatever the gate
    // decided (sweep2b)
    assert_eq!(
        missed,
        PYTHS_SPELLINGS.len() - 3 - 5,
        "{missed} spellings escaped"
    );
}

/// sweep2b (#663 r2): every spelling the RESOLVER maps to a stdlib facade, beyond `pyths.<m>`:
/// `pyths.stdlib.<m>` in each import form. (program, the key of its bare twin)
const RESOLVER_SPELLINGS: &[(&str, &str)] = &[
    (
        "from pyths.stdlib.math import factorial\nprint(factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    (
        "from pyths.stdlib.math import factorial as f\n",
        "LINC:A:math.factorial",
    ),
    (
        "import pyths.stdlib.math as m\nprint(m.factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    (
        "import pyths.stdlib.math\nprint(pyths.stdlib.math.factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    (
        "from pyths.stdlib.datetime import time\n",
        "LINC:A:datetime.time",
    ),
    ("import pyths.stdlib.os\n", "LINC:M:-.os"),
    ("from pyths.stdlib.os import path\n", "LINC:M:-.os"),
    // the package form: each imported NAME is the module the resolver maps `pyths.stdlib.<name>` to
    (
        "from pyths.stdlib import math\nprint(math.factorial(5))\n",
        "LINC:A:math.factorial",
    ),
    ("from pyths.stdlib import os\n", "LINC:M:-.os"),
];

/// Resolved specifiers the runtime package does not export: refused at the resolver's exit.
const UNLISTED_SPECIFIERS: &[(&str, &str)] = &[
    ("import pyths.stdlib\n", "LINC:M:-.stdlib"),
    ("from pyths.nonexistent import x\n", "LINC:M:-.nonexistent"),
    (
        "from pyths.stdlib import nonexistent\n",
        "LINC:M:-.nonexistent",
    ),
    ("from pyths import nonexistent\n", "LINC:M:-.nonexistent"),
    ("import pyths.utils\n", "LINC:M:-.utils"),
];

#[test]
fn spots_663_resolver_spellings_carry_the_resolved_key() {
    for (src, key) in RESOLVER_SPELLINGS.iter().chain(UNLISTED_SPECIFIERS) {
        let errs = compile_errors(src, None);
        assert!(
            errs.iter().any(|e| e.starts_with(key)),
            "{src:?}: expected a refusal keyed {key}, got {errs:?}"
        );
    }
    for src in [
        "from pyths.stdlib.math import sqrt\nprint(sqrt(4.0))\n",
        "import pyths.stdlib.math\nprint(pyths.stdlib.math.sqrt(4.0))\n",
        "from pyths.stdlib.math import *\nprint(sqrt(4.0))\n",
        "import pyths.utils.tenacity\n",
        "from pyths.asyncio import sleep\n",
        "import pyths.web\n",
        "from pyths.stdlib import math\nprint(math.sqrt(4.0))\n",
        "from pyths.stdlib import math as m, json\nprint(m.sqrt(4.0), json.dumps([1]))\n",
    ] {
        assert!(
            compile_errors(src, None).is_empty(),
            "{src:?} must compile clean"
        );
    }
}

/// The gate decides on the spelling again: the `pyths.stdlib.<m>` spellings escape the table.
#[test]
fn control_n663_gate_on_spelling_is_red() {
    let escaped = RESOLVER_SPELLINGS
        .iter()
        .filter(|(src, key)| {
            !compile_errors(src, Some("n663_gate_on_spelling"))
                .iter()
                .any(|e| e.starts_with(key))
        })
        .count();
    // the three `from` forms of the A axis escape (`from pyths.stdlib import os` reaches the
    // resolver's exit through the package arm's fallback and is refused there); `import pyths.stdlib.math [as m]` + an attribute
    // read is decided by the namespace read (`stdlib_ns_of`, keyed by the resolver), and the two
    // `pyths.stdlib.os` rows still meet the resolver's exit check (`stdlib/os` is not exported)
    assert_eq!(escaped, 3, "{escaped} escaped");
}

/// The package arm decided by spelling again (`from pyths import <m>` only): `from pyths.stdlib
/// import <m>` falls to the plain `from` path, which resolves the package itself (unlisted).
#[test]
fn control_n663_from_package_spelled_is_red() {
    let src = "from pyths.stdlib import math\nprint(math.sqrt(4.0))\n";
    assert!(compile_errors(src, None).is_empty(), "clean on head");
    let errs = compile_errors(src, Some("n663_from_package_spelled"));
    assert!(
        errs.iter().any(|e| e.starts_with("LINC:M:-.stdlib")),
        "the control must refuse the package spelling, got {errs:?}"
    );
}

/// The resolver's exit check off: an unlisted specifier is no longer refused with its key. The final-module
/// sink is a second, independent judge of a specifier the text imports: it is switched off for these
/// compilations, so the control proves the resolver's exit alone.
#[test]
fn control_n663_no_export_map_check_is_red() {
    for (src, key) in UNLISTED_SPECIFIERS {
        crate::module_sink::SPEC_OFF.with(|c| c.set(true));
        let errs = compile_errors(src, Some("n663_no_export_map_check"));
        crate::module_sink::SPEC_OFF.with(|c| c.set(false));
        assert!(
            !errs.iter().any(|e| e.starts_with(key)),
            "{src:?}: the control must let it through, got {errs:?}"
        );
    }
}

/// One export-map entry dropped (`stdlib/math`): an admitted import of it is refused at the exit.
#[test]
fn control_n663_export_map_drop_math_is_red() {
    for src in [
        "from math import sqrt\n",
        "import math\n",
        "from pyths.stdlib.math import sqrt\n",
        "from pyths import math\n",
    ] {
        assert!(
            compile_errors(src, None).is_empty(),
            "{src:?} clean on head"
        );
        let errs = compile_errors(src, Some("n663_export_map_drop_math"));
        assert!(
            errs.iter().any(|e| e.starts_with("LINC:M:-.math")),
            "{src:?}: the dropped entry must refuse it, got {errs:?}"
        );
    }
}

/// A NEW alias arm in the resolver (`pyths.std.<m>`) is decided by the key it resolves to, with
/// no spelling rule added anywhere: the admitted-but-refused `factorial` is refused, `sqrt` is
/// admitted. Without the arm the spelling resolves off the export map and is refused there.
#[test]
fn control_n663_resolver_new_alias_is_keyed() {
    let f = compile_errors(
        "from pyths.std.math import factorial\n",
        Some("n663_resolver_new_alias"),
    );
    assert!(
        f.iter().any(|e| e.starts_with("LINC:A:math.factorial")),
        "{f:?}"
    );
    let s = compile_errors(
        "from pyths.std.math import sqrt\n",
        Some("n663_resolver_new_alias"),
    );
    assert!(s.is_empty(), "{s:?}");
    let off = compile_errors("from pyths.std.math import sqrt\n", None);
    assert!(
        off.iter().any(|e| e.starts_with("LINC:M:-.std.math")),
        "{off:?}"
    );
}

// #588: a module's import binders are attributes of the module. CPython `IMPORT_FROM` / `IMPORT_NAME`
// + `STORE_NAME` put the imported object in the importing module's `__dict__`, and
// `_PyEval_ImportFrom` / `module_getattro` read it from there; the emitter therefore exports every
// module-level import binder of a local module (and never an external / stdlib one, which the
// bundle linker does not carry).

fn module_js(src: &str, fault: Option<&str>) -> String {
    test_faults::set_thread(fault);
    let module = pyths_parser::parse(src).expect("parse");
    let js = crate::codegen(&module);
    test_faults::set_thread(None);
    js
}

/// (tag, module source, names that must be exported)
const IMPORT_BINDERS: &[(&str, &str, &[&str])] = &[
    ("rel_from", "from .mm import TABLE\n", &["TABLE"]),
    ("rel_from_as", "from .mm import TABLE as T\n", &["T"]),
    ("rel_two", "from .mm import A, B\n", &["A", "B"]),
    ("dot_only", "from . import mm\n", &["mm"]),
    (
        "try_import",
        "try:\n    from .mm import V\nexcept ImportError:\n    V = 0\n",
        &["V"],
    ),
];

fn exports_name(js: &str, name: &str) -> bool {
    js.lines().any(|l| {
        let l = l.trim();
        l.starts_with("export ")
            && (l.contains(&format!(" {name},"))
                || l.contains(&format!(" {name} }}"))
                || l.contains(&format!("as {name},"))
                || l.contains(&format!("as {name} }}"))
                || l.contains(&format!("let {name}"))
                || l.contains(&format!("const {name}")))
    })
}

#[test]
fn spots_588_import_binders_are_module_attributes() {
    for (tag, src, names) in IMPORT_BINDERS {
        let js = module_js(src, None);
        for n in *names {
            assert!(exports_name(&js, n), "{tag}: {n} not exported\n{js}");
        }
    }
}

#[test]
fn spots_588_external_imports_are_not_exported() {
    // a stdlib import is not carried by the bundle linker: exporting it would export an unlinked name.
    let js = module_js("import math\nfrom math import floor\nX = 1\n", None);
    assert!(exports_name(&js, "X"), "{js}");
    assert!(
        !exports_name(&js, "math") && !exports_name(&js, "floor"),
        "{js}"
    );
}

#[test]
fn control_n588_no_import_reexport_is_red() {
    let mut missed = 0;
    for (_, src, names) in IMPORT_BINDERS {
        let js = module_js(src, Some("n588_no_import_reexport"));
        if names.iter().any(|n| !exports_name(&js, n)) {
            missed += 1;
        }
    }
    assert_eq!(
        missed,
        IMPORT_BINDERS.len(),
        "the control must drop every import re-export"
    );
}

#[test]
fn spots_588_use_server_module_publishes_no_imported_helper() {
    // server actions: the host accepts only `async` function exports in a `"use server"` module.
    let js = module_js(
        "\"use server\"\nfrom .h import helper\nasync def act():\n    return helper()\n",
        None,
    );
    assert!(
        exports_name(&js, "act") || js.contains("export async function act"),
        "{js}"
    );
    assert!(!js.contains("export { helper }"), "{js}");
}

// #592: class-body statements run at class-definition time, in body order, against the class
// namespace (CPython `codegen_class_body`: the block compiled as ordinary statements whose
// STORE_NAME / LOAD_NAME use the class namespace first). Control `n592_class_body_in_class`:
// main's lowering (inside the JS class / refused).

/// (tag, program, CPython 3.14 stdout)
const CLASS_BODIES: &[(&str, &str, &str)] = &[
    (
        "issue_global_subscript",
        "xs = [0]\nclass C:\n    xs[0] = 5\nprint(xs)\n",
        "[5]",
    ),
    (
        "issue_attribute",
        "class O: pass\no = O()\nclass D:\n    o.p = 1\nprint(o.p)\n",
        "1",
    ),
    (
        "issue_chained",
        "class E:\n    a = b = 1\nprint(E.a, E.b)\n",
        "1 1",
    ),
    (
        "issue_print",
        "class F:\n    print(\"hi\")\nprint(\"after\")\n",
        "hi\nafter",
    ),
    (
        "issue_class_attr_receiver",
        "class C:\n    ys = [0]\n    ys[0] = 5\nprint(C.ys)\n",
        "[5]",
    ),
    (
        "annotation_only_subscript",
        "xs = [0]\nclass C:\n    xs[0]: int\nprint(xs)\n",
        "[0]",
    ),
    (
        "mixed_block",
        "log = []\nclass C:\n    log.append(1)\n    a = 1\n    log.append(a)\n    b = a + 1\n    log.append(b)\nprint(log, C.b)\n",
        "[1, 1, 2] 2",
    ),
    (
        "aug_star_mixed_chained",
        "class C:\n    n = 1\n    n += 2\n    ys = [0]\n    ys[0] += 5\n    a, *b, c = range(5)\n    p, ys[0] = 7, 9\n    q = r = ys\nprint(C.n, C.ys, C.a, C.b, C.c, C.p, C.q is C.r, C.q is C.ys)\n",
        "3 [9] 0 [1, 2, 3] 4 7 True True",
    ),
    (
        "shadowed_receiver_and_aug",
        "xs = [0]\nclass C:\n    xs = [1]\n    xs[0] = 5\nprint(xs, C.xs)\nclass D:\n    xs[0] = 6\nprint(xs)\ntotal = 10\nclass E:\n    total += 1\nprint(total, E.total)\n",
        "[0] [5]\n[6]\n10 11",
    ),
    (
        "annotated_attribute",
        "class O: pass\no = O()\nclass C:\n    o.p: int\n    o.q: int = 3\n    k: int\nprint(o.q, hasattr(o, 'p'), hasattr(C, 'k'))\n",
        "3 False False",
    ),
    (
        "outer_name_in_chain_and_pattern",
        "g = 0\nclass C:\n    global g\n    g = a = [1]\n    b, g = 2, 3\nprint(g, C.a, C.b, hasattr(C, \"g\"))\ndef f():\n    h = 0\n    class D:\n        nonlocal h\n        h = k = 5\n    return h, D.k\nprint(f())\n",
        "3 [1] 2 False\n(5, 5)",
    ),
];

#[test]
fn spots_592_class_bodies_run_in_order_against_the_class_namespace() {
    for (tag, src, want) in CLASS_BODIES {
        let (ok, out, err) = run(src, tag, None);
        assert!(
            ok && out == *want,
            "{tag}: want {want:?}, got {out:?}\n{err}"
        );
    }
}

#[test]
fn control_n592_class_body_in_class_is_red() {
    let mut differ = 0;
    for (tag, src, want) in CLASS_BODIES {
        let module = pyths_parser::parse(src).expect("parse");
        test_faults::set_thread(Some("n592_class_body_in_class"));
        let out = crate::codegen_certified(&module, &crate::CodegenOptions::default());
        test_faults::set_thread(None);
        let refused = !out.errors.is_empty();
        let (ok, got, _) = run(src, tag, Some("n592_class_body_in_class"));
        if refused || !ok || got != *want {
            differ += 1;
        }
    }
    // every row but the two main already ran (`print` in a class body: #535; a mixed block of plain
    // names and expression statements)
    assert_eq!(
        differ,
        CLASS_BODIES.len() - 2,
        "the control must break every lowered form"
    );
}

/// #592: an attribute store through a receiver name the class body binds (before or after the
/// store) is refused at compile time, as on main; the module-level receiver keeps the lowering.
/// Control `n592_attr_receiver_class_binding_routed`: the bound-before row prints `False True`
/// (the module-level `Box`), CPython 3.14.7 prints `True False`.
#[test]
fn class_body_attr_store_through_class_binding_is_refused() {
    let pre = "class Other:\n    pass\nclass Box:\n    pass\n";
    let before = format!("{pre}class C:\n    Box = Other\n    Box.tag = 7\nprint(hasattr(Other, 'tag'), hasattr(Box, 'tag'))\n");
    let after = format!("{pre}class C:\n    Box.tag = 7\n    Box = Other\nprint(hasattr(Other, 'tag'), hasattr(Box, 'tag'))\n");
    let unbound = format!(
        "{pre}class C:\n    Box.tag = 7\nprint(hasattr(Other, 'tag'), hasattr(Box, 'tag'))\n"
    );
    for src in [&before, &after] {
        let errs = compile_errors(src, None);
        assert!(
            errs.iter()
                .any(|e| e.contains("attribute assignment directly in a class body")),
            "{src}: {errs:?}"
        );
    }
    let (ok, out, err) = run(&unbound, "attr_recv_unbound", None);
    assert!(ok && out == "False True", "{out:?}\n{err}");
    // control: the routed lowering writes the module-level `Box`
    assert!(compile_errors(&before, Some("n592_attr_receiver_class_binding_routed")).is_empty());
    let (ok, out, _) = run(
        &before,
        "attr_recv_routed",
        Some("n592_attr_receiver_class_binding_routed"),
    );
    assert!(
        ok && out == "False True",
        "control must print the module object's view: {out:?}"
    );
}

/// sweep2b: a walrus at a class-block position (CPython `symtable.c`: every target / value /
/// default / decorator / base sub-expression of a class-body statement is visited in the class
/// block, so the walrus is `STORE_NAME` into the class namespace). (tag, program, CPython 3.14.7).
const CLASS_BLOCK_WALRUS: &[(&str, &str, &str)] = &[
    (
        "aug_index",
        "k = 10\nclass C:\n    xs = [0]\n    xs[(k := 0)] += 1\nprint(k, hasattr(C, \"k\"), C.xs)\n",
        "10 True [1]",
    ),
    (
        "annassign_novalue_index",
        "k = 10\nclass C:\n    xs = [0]\n    xs[(k := 0)]: int\nprint(k, hasattr(C, \"k\"), C.xs)\n",
        "10 True [0]",
    ),
    (
        "assign_slice_lower",
        "k = 10\nclass C:\n    xs = [0, 1, 2]\n    xs[(k := 1):] = [7]\nprint(k, C.k, C.xs)\n",
        "10 1 [0, 7]",
    ),
    (
        "assign_chain_second",
        "k = 10\nclass C:\n    xs = [0, 1]\n    a = xs[(k := 1)] = 9\nprint(k, C.k, C.a, C.xs)\n",
        "10 1 9 [0, 9]",
    ),
    (
        "lambda_default_index",
        "k = 10\nclass C:\n    xs = [0, 1]\n    xs[(lambda y=(k := 1): y)()] = 5\nprint(k, C.k, C.xs)\n",
        "10 1 [0, 5]",
    ),
];

#[test]
fn spots_592_class_block_walrus_binds_the_class() {
    for (tag, src, want) in CLASS_BLOCK_WALRUS {
        let (ok, out, err) = run(src, tag, None);
        assert!(
            ok && out == *want,
            "{tag}: want {want:?}, got {out:?}\n{err}"
        );
    }
}

/// The census control: with the census back to values only, the class-block sink refuses every
/// target walrus the other binder census (`collect_module_bound_names`, plain `Assign` targets)
/// does not see -- the augmented, annotated and lambda-default rows -- at compile time (loud);
/// with the sink open as well (round 1), the same rows store into the module `let` (a wrong
/// value, or a missing class attribute).
#[test]
fn control_n592_walrus_census_and_sink_are_red() {
    const ONLY_THE_STATEMENT_CENSUS: &[&str] = &[
        "aug_index",
        "annassign_novalue_index",
        "lambda_default_index",
    ];
    let mut refused = Vec::new();
    let mut differ = Vec::new();
    for (tag, src, want) in CLASS_BLOCK_WALRUS {
        let module = pyths_parser::parse(src).expect("parse");
        test_faults::set_thread(Some("n592_walrus_census_values_only"));
        let out = crate::codegen_certified(&module, &crate::CodegenOptions::default());
        test_faults::set_thread(None);
        if out
            .errors
            .iter()
            .any(|e| e.contains("assignment expression"))
        {
            refused.push(*tag);
        }
        let (ok, got, _) = run(src, tag, Some("n592_walrus_sink_open"));
        if !ok || got != *want {
            differ.push(*tag);
        }
    }
    assert_eq!(
        refused, ONLY_THE_STATEMENT_CENSUS,
        "census control: refused at the sink"
    );
    assert_eq!(
        differ, ONLY_THE_STATEMENT_CENSUS,
        "sink-open control: differs from CPython"
    );
}

/// sweep2b: a walrus in a lambda body binds a LOCAL of the lambda block (`symtable.c`), never the
/// enclosing binding. (tag, program, CPython 3.14.7)
const LAMBDA_BLOCK_WALRUS: &[(&str, &str, &str)] = &[
    (
        "module",
        "k = 10\nf = lambda: (k := 1)\nprint(f(), k)\n",
        "1 10",
    ),
    (
        "class",
        "k = 10\nclass C:\n    f = lambda: (k := 1)\nprint(C.f(), k)\n",
        "1 10",
    ),
    (
        "function",
        "def g():\n    k = 10\n    f = lambda: (k := 1)\n    return f(), k\nprint(g())\n",
        "(1, 10)",
    ),
    (
        "comprehension_in_lambda",
        "k = 10\nf = lambda: [(k := i) for i in range(3)] and k\nprint(f(), k)\n",
        "2 10",
    ),
];

#[test]
fn spots_lambda_block_walrus_is_local() {
    for (tag, src, want) in LAMBDA_BLOCK_WALRUS {
        let (ok, out, err) = run(src, tag, None);
        assert!(
            ok && out == *want,
            "{tag}: want {want:?}, got {out:?}\n{err}"
        );
    }
}

#[test]
fn control_n592_lambda_walrus_leaks_is_red() {
    let differ = LAMBDA_BLOCK_WALRUS
        .iter()
        .filter(|(tag, src, want)| {
            let (ok, out, _) = run(src, tag, Some("n592_lambda_walrus_leaks"));
            !ok || out != *want
        })
        .count();
    assert_eq!(differ, LAMBDA_BLOCK_WALRUS.len());
}

// ---- sweep2c #663: a dotted namespace keeps its admitted attributes ----

/// (program, the raw member read the attribute must lower to). CPython runs the bare twin
/// (`import copy` ...): the attribute is the module's function, never a dict method of the object
/// standing in for the package.
const DOTTED_NS_READS: &[(&str, &str)] = &[
    (
        "import pyths.stdlib.copy\nx = pyths.stdlib.copy.copy\n",
        ".copy.copy",
    ),
    (
        "import pyths.copy\nx = pyths.copy.copy\n",
        "pyths.copy.copy",
    ),
    (
        "import pyths.stdlib.copy\nx = pyths.stdlib.copy.deepcopy\n",
        ".copy.deepcopy",
    ),
    (
        "import pyths.stdlib.copy\ny = pyths.stdlib.copy.copy([1])\n",
        "pyths.stdlib.copy.copy(",
    ),
];

fn emitted(src: &str, fault: Option<&str>) -> String {
    test_faults::set_thread(fault);
    let js = crate::codegen_inline(&pyths_parser::parse(src).expect("parse"));
    test_faults::set_thread(None);
    js
}

#[test]
fn spots_663_dotted_namespace_attribute_is_a_module_read() {
    for (src, want) in DOTTED_NS_READS {
        let js = emitted(src, None);
        assert!(js.contains(want), "{src:?}: want {want:?} in\n{js}");
        assert!(
            !js.contains("\"copy\"), \"copy\")") && !js.contains("), \"deepcopy\")"),
            "{src:?}: the module attribute went through the generic attribute path\n{js}"
        );
    }
}

#[test]
fn control_n663_dotted_ns_bound_method_is_red() {
    let red = DOTTED_NS_READS
        .iter()
        .filter(|(src, want)| !emitted(src, Some("n663_dotted_ns_bound_method")).contains(want))
        .count();
    assert_eq!(red, DOTTED_NS_READS.len());
}

// ---- sweep2c #588: a capitalised callee bound by a local-module import is called by its value ----

const IMPORTED_CALLEES: &[&str] = &[
    "from .m import X\ny = X()\n",
    "from .m import f as X\ny = X(1, k=2)\n",
    "from ..pkg.m import Thing\ny = Thing()\n",
];

#[test]
fn spots_588_imported_capitalised_callee_is_called_by_value() {
    for src in IMPORTED_CALLEES {
        let js = emitted(src, None);
        assert!(
            js.contains("__pyCall("),
            "{src:?}: want the value-decided call in\n{js}"
        );
        assert!(
            !js.contains("new X(") && !js.contains("new Thing("),
            "{src:?}\n{js}"
        );
    }
    // a function-scope rebinding of the same name is the function binding's (unchanged path), and a
    // class this module defines is still constructed directly
    let js = emitted("class X:\n    pass\ny = X()\n", None);
    assert!(js.contains("new X("), "{js}");
}

#[test]
fn control_n588_imported_callee_new_is_red() {
    let red = IMPORTED_CALLEES
        .iter()
        .filter(|src| {
            let js = emitted(src, Some("n588_imported_callee_new"));
            js.contains("new X(") || js.contains("new Thing(")
        })
        .count();
    assert_eq!(red, IMPORTED_CALLEES.len());
}

/// sweep2c (R3.8): (tag, program, CPython's output): a match capture read outside its own case is the
/// enclosing block's binding (`codegen.c:codegen_pattern_capture` -> STORE_FAST / STORE_NAME).
const CAPTURE_LEAKS: &[(&str, &str, &str)] = &[
    (
        "module_after",
        "match 7:\n    case myname:\n        pass\nprint(myname)\n",
        "7",
    ),
    (
        "module_global_stmt",
        "global myname\nmatch 7:\n    case myname:\n        pass\nprint(myname)\n",
        "7",
    ),
    (
        "function_after",
        "def f():\n    match 7:\n        case ExceptionGroup:\n            pass\n    return ExceptionGroup\nprint(f())\n",
        "7",
    ),
    (
        "star_and_closure",
        "def g():\n    match [1, 2]:\n        case [a, *rest]:\n            pass\n    return (lambda: (a, rest))()\nprint(g())\n",
        "(1, [2])",
    ),
    (
        "never_bound",
        "def f():\n    match 7:\n        case 7:\n            pass\n        case y:\n            pass\n    return y\ntry:\n    f()\nexcept UnboundLocalError:\n    print('ULE')\n",
        "ULE",
    ),
];

#[test]
fn spots_631_match_capture_outlives_its_case() {
    for (tag, src, want) in CAPTURE_LEAKS {
        let (ok, out, err) = run(src, &format!("capleak_{tag}"), None);
        assert!(
            ok && out == *want,
            "{tag}: want {want:?}, got {out:?} {err}"
        );
    }
    // a capture read only inside its own case keeps its case-block `let` (no emission change)
    let js = emitted("match 7:\n    case q:\n        print(q)\n", None);
    assert!(js.contains("let q = "), "{js}");
}

#[test]
fn control_n631_capture_leak_unhoisted_is_red() {
    let red = CAPTURE_LEAKS
        .iter()
        .filter(|(tag, src, want)| {
            let (ok, out, _) = run(
                src,
                &format!("capleak_ctl_{tag}"),
                Some("n631_capture_leak_unhoisted"),
            );
            !(ok && out == *want)
        })
        .count();
    assert!(red >= CAPTURE_LEAKS.len() - 1, "{red}");
}

// ---- #756: a statement in a `@dataclass` body takes the plain class body's decision ----

/// (tag, body lines after the field `x: int`): each is refused in a plain class body (#537); the dataclass
/// body is refused with the same diagnostic, never dropped.
const DATACLASS_BODY_REFUSED: &[(&str, &str)] = &[
    ("if", "    if DEBUG:\n        label = 'debug'\n    else:\n        label = 'prod'\n"),
    ("for", "    for k in (1, 2):\n        total = k\n"),
    ("while", "    i = 0\n    while i < 2:\n        i = i + 1\n"),
    ("with", "    with CM() as v:\n        w = v\n"),
    ("try", "    try:\n        tv = 1\n    except Exception:\n        tv = 2\n"),
    ("import", "    import math\n"),
    ("from_import", "    from math import pi\n"),
    ("del", "    tmp = 1\n    del tmp\n"),
    ("assert", "    assert DEBUG\n"),
    ("match", "    match DEBUG:\n        case True:\n            mv = 1\n        case _:\n            mv = 2\n"),
];

/// (tag, body lines after the field `x: int`, the probe printed after `C(1)`, CPython 3.14.7's output): the
/// forms a dataclass body keeps lowering.
const DATACLASS_BODY_KEPT: &[(&str, &str, &str, &str)] = &[
    ("pass", "    pass\n", "1", "C(x=1) 1"),
    ("docstring", "    \"\"\"doc\"\"\"\n", "1", "C(x=1) 1"),
    (
        "field_default",
        "    y: int = 3\n",
        "C(1).y",
        "C(x=1, y=3) 3",
    ),
    (
        "factory",
        "    z: list = field(default_factory=list)\n",
        "C(1).z",
        "C(x=1, z=[]) []",
    ),
    (
        "classvar",
        "    cv: ClassVar[int] = 7\n",
        "C.cv",
        "C(x=1) 7",
    ),
    ("attr", "    a = 5\n", "C.a", "C(x=1) 5"),
    (
        "attr_tuple",
        "    p, q = 1, 2\n",
        "(C.p, C.q)",
        "C(x=1) (1, 2)",
    ),
    (
        "method",
        "    def m(self):\n        return self.x + 1\n",
        "C(1).m()",
        "C(x=1) 2",
    ),
    (
        "staticmethod",
        "    @staticmethod\n    def s():\n        return 11\n",
        "C.s()",
        "C(x=1) 11",
    ),
    (
        "property",
        "    @property\n    def pr(self):\n        return self.x * 2\n",
        "C(3).pr",
        "C(x=1) 6",
    ),
    (
        "expr_call",
        "    log.append('ran')\n",
        "log",
        "C(x=1) ['ran']",
    ),
    (
        "nested_class",
        "    class Inner:\n        v = 3\n",
        "C.Inner.v",
        "C(x=1) 3",
    ),
    ("augassign", "    y2 = 1\n    y2 += 2\n", "C.y2", "C(x=1) 3"),
    ("global", "    global G\n    G = 5\n", "G", "C(x=1) 5"),
    (
        "if_global",
        "    global G\n    if DEBUG:\n        G = 6\n",
        "G",
        "C(x=1) 6",
    ),
];

const DATACLASS_PRELUDE: &str = "from dataclasses import dataclass, field\nfrom typing import ClassVar\n\
DEBUG = True\nG = 0\nlog = []\nclass CM:\n    def __enter__(self):\n        return 5\n    def __exit__(self, *a):\n        return False\n";

fn dataclass_program(deco: &str, body: &str, probe: &str) -> String {
    format!(
        "{DATACLASS_PRELUDE}{deco}\nclass C:\n    x: int\n{body}print(repr(C(1)), repr({probe}))\n"
    )
}

fn plain_twin(body: &str) -> String {
    format!("{DATACLASS_PRELUDE}class C:\n    x: int\n{body}print(1)\n")
}

/// #756 SPOT: each statement kind above is refused in a `@dataclass` / `@dataclass(...)` body with the
/// diagnostic its plain class twin gets; the kept forms print CPython's output. Control
/// `refuse2_dataclass_if_dropped` (the `if` dropped again): see the control test below.
#[test]
fn dataclass_body_statement_takes_the_plain_class_body_decision() {
    for deco in ["@dataclass", "@dataclass(eq=True, repr=True)"] {
        for (tag, body) in DATACLASS_BODY_REFUSED {
            let dc = compile_errors(&dataclass_program(deco, body, "1"), None);
            let twin = compile_errors(&plain_twin(body), None);
            assert!(
                !dc.is_empty() && dc == twin,
                "{deco} {tag}: dataclass {dc:?} vs plain {twin:?}"
            );
            assert!(
                dc.iter()
                    .all(|e| e.contains("statement directly in a class body")),
                "{deco} {tag}: {dc:?}"
            );
        }
        for (tag, body, probe, want) in DATACLASS_BODY_KEPT {
            let src = dataclass_program(deco, body, probe);
            assert!(
                compile_errors(&src, None).is_empty(),
                "{deco} {tag} refused"
            );
            let (ok, out, err) = run(&src, &format!("dc756_{tag}_{}", deco.len()), None);
            assert!(
                ok && out == *want,
                "{deco} {tag}: want {want:?}, got {out:?}\n{err}"
            );
        }
    }
}

/// Control for the SPOT above: the `if` row compiles and prints `None` for `C.label` (main's dropped
/// statement; CPython prints `'debug'`), and widening the refusal to a plain attribute assignment refuses the
/// kept `attr` row.
#[test]
fn control_refuse2_dataclass_body_is_red() {
    let (_, if_body) = DATACLASS_BODY_REFUSED[0];
    let src = dataclass_program("@dataclass", if_body, "C.label");
    assert!(compile_errors(&src, Some("refuse2_dataclass_if_dropped")).is_empty());
    let (ok, out, _) = run(&src, "dc756_ctl_if", Some("refuse2_dataclass_if_dropped"));
    assert!(ok && out == "C(x=1) None", "control: {out:?}");
    let (_, attr_body, probe, _) = DATACLASS_BODY_KEPT[5];
    let errs = compile_errors(
        &dataclass_program("@dataclass", attr_body, probe),
        Some("refuse2_dataclass_assign_refused"),
    );
    assert!(
        errs.iter()
            .any(|e| e.contains("a `assignment` statement directly in a class body")),
        "control: {errs:?}"
    );
}
