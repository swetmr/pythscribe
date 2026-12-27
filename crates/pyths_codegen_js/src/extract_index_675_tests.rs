//! #675 items 3 and 4: the inline extractor's name index (`package_runtime_slices`) and its membership test
//! (`inline_defined_names`).

use crate::emit::JsCodegen;

/// Item 3: every name a slice binds at its top level resolves to that slice (a grouped `const A = .., B = ..`
/// indexed only `A` on main), and extracting the second declarator alone carries its declaration.
#[test]
fn every_declarator_of_a_grouped_declaration_is_indexed() {
    let (slices, by_name) = JsCodegen::package_runtime_slices();
    for (i, (_, text)) in slices.iter().enumerate() {
        for n in crate::reserved::top_level_declared_names(text) {
            assert!(
                by_name.contains_key(&n),
                "slice {i} binds `{n}` but the index lacks it"
            );
        }
    }
    // witnesses from the package sources (second declarators)
    for n in [
        "__PY_IX_DUMMY",
        "__PY_AS_ELT",
        "__SUM_LONG_LIM",
        "__PY_DICT_MISS",
    ] {
        assert!(by_name.contains_key(n), "{n}");
    }
    let rt = crate::emit::inline_runtime_for_test(&["__PY_IX_DUMMY"]);
    assert!(
        rt.contains("const __PY_IX_EMPTY = -1, __PY_IX_DUMMY = -2;"),
        "the grouped declaration is extracted"
    );
}

/// Item 4: only a TOP-LEVEL declaration counts as defined (main matched `function f(` anywhere in the text,
/// so a helper defined inside another kept the top-level one from being extracted).
#[test]
fn only_top_level_declarations_count_as_defined() {
    let rt = "function outer() {\n    function f(x) { return x; }\n    const g = 1;\n}\nconst h = 2, k = 3;\n";
    let d = JsCodegen::inline_defined_names(rt);
    assert!(
        d.contains("outer") && d.contains("h") && d.contains("k"),
        "{d:?}"
    );
    assert!(
        !d.contains("f") && !d.contains("g"),
        "a nested definition is not top-level: {d:?}"
    );
    // the substring forms main accepted: a longer name is not the name
    let d = JsCodegen::inline_defined_names("const fooBar = 1;\nfunction fooBaz() {}\n");
    assert!(!d.contains("foo"));
}
