//! A dotted import inside a class (`import __p.q` in class `A`) imports the module `__p.q` and binds the
//! class-private name of its first component, `_A__p` (CPython: `IMPORT_NAME '__p.q'`, `STORE_FAST '_A__p'`).
//! The emitted import resolves the module path as written, and the head object it grafts the module onto is
//! the private binding every reference in the class reads.

fn compile(source: &str) -> String {
    let module = pyths_parser::parse(source).expect("parse failed");
    pyths_codegen_js::codegen(&module)
}

#[test]
fn dotted_import_in_a_class_binds_the_private_head_and_imports_the_written_module() {
    let js = compile(
        "class A:\n    def f(self):\n        import __p.q\n        return __p.q.answer\nprint(A().f())\n",
    );
    // the module is resolved from `__p.q` (the default npm spelling turns `_` into `-`),
    // never from the bound spelling `_A__p.q`
    assert!(js.contains("from \"--p/q\";"), "module path:\n{js}");
    assert!(
        !js.contains("_A--p") && !js.contains("\"_A__p"),
        "bound name used as a module:\n{js}"
    );
    // the head object is the private binding, and the reference reads it
    assert!(js.contains("let _A__p = {};"), "head binding:\n{js}");
    assert!(js.contains("_A__p.q = $pyimp__A__p_q_"), "graft:\n{js}");
    assert!(!js.contains("let __p = {}"), "unmangled head bound:\n{js}");
}

#[test]
fn aliased_dotted_import_in_a_class_binds_only_the_private_alias() {
    let js = compile(
        "class A:\n    def f(self):\n        import __p.q as __r\n        return __r.answer\nprint(A().f())\n",
    );
    assert!(js.contains("from \"--p/q\";"), "module path:\n{js}");
    assert!(js.contains("_A__r"), "alias binding:\n{js}");
    assert!(
        !js.contains("let _A__p"),
        "an aliased import binds no head:\n{js}"
    );
}

#[test]
fn dotted_import_outside_a_class_is_unchanged() {
    let js = compile("import __p.q\nprint(__p.q.answer)\n");
    assert!(js.contains("from \"--p/q\";"), "module path:\n{js}");
    assert!(js.contains("let __p = {};"), "head binding:\n{js}");
}
