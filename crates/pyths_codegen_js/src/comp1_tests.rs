//! comp1 (#697, #698): inside @component / @psx only element-list names become elements, a program's own
//! binding of a list name is refused, and an unprovided from-import name is refused at the import. Each
//! gate has a paired control (a registered fault) that must turn the same assertion RED.
use crate::test_faults;

fn errors(src: &str, fault: Option<&str>) -> Vec<String> {
    test_faults::set_thread(fault);
    let module = pyths_parser::parse(src).expect("parse");
    let errs = crate::codegen_inline_checked(&module).errors;
    test_faults::set_thread(None);
    errs
}

const C: &str = "from pyths.react import component\n";

fn refused(src: &str, fault: Option<&str>, needle: &str) -> bool {
    errors(src, fault).iter().any(|e| e.contains(needle))
}

#[test]
fn test_comp1_list_name_is_element_and_its_control() {
    let src = format!("{C}@component\ndef T():\n    return div(summary(\"x\"))\n");
    assert!(errors(&src, None).is_empty());
    // control: `summary` dropped from the list -> the fixture no longer compiles
    assert!(refused(
        &src,
        Some("comp1_drop_element"),
        "PSX:not-an-element: `summary`"
    ));
}

#[test]
fn test_comp1_unknown_lowercase_call_is_refused_and_its_control() {
    for site in [
        "replace(1)",
        "div(replace(1))",
        "div(foo(x=1))",
        "dvi(\"a\")",
    ] {
        let src = format!("{C}@component\ndef T():\n    return {site}\n");
        assert!(refused(&src, None, "PSX:not-an-element"), "{site}");
        assert!(
            errors(&src, Some("comp1_unknown_is_element")).is_empty(),
            "{site}"
        );
    }
}

#[test]
fn test_comp1_own_binding_of_a_list_name_is_refused_and_its_control() {
    for pre in [
        "def summary(x):\n    return x\n",
        "class summary:\n    pass\n",
        "from h import summary\n",
    ] {
        for body in [
            "    return p(summary(1))\n",
            "    v = summary(1)\n    return p(v)\n",
        ] {
            let src = format!("{C}{pre}@component\ndef T():\n{body}");
            assert!(
                refused(&src, None, "PSX:element-collision: `summary`"),
                "{src}"
            );
            assert!(
                errors(&src, Some("comp1_collision_off")).is_empty(),
                "{src}"
            );
        }
    }
    // a module binding below the component is visible at call time
    let late = format!("{C}@component\ndef T():\n    return p(label(1))\nlabel = str\n");
    assert!(refused(&late, None, "PSX:element-collision: `label`"));
    // read / passed only is not a collision
    let read = format!("{C}title = 'Report'\n@component\ndef T():\n    return h1(title)\n");
    assert!(errors(&read, None).is_empty());
}

#[test]
fn test_comp1_unprovided_from_import_is_refused_and_its_control() {
    for (m, n) in [
        ("dataclasses", "replace"),
        ("dataclasses", "asdict"),
        ("typing", "cast"),
        ("typing", "TypedDict"),
        ("typing", "Protocol"),
        ("asyncio", "Event"),
    ] {
        let src = format!("from {m} import {n} as zz\nprint(zz)\n");
        assert!(refused(&src, None, &format!("LINC:A:{m}.{n}:")), "{m}.{n}");
        // comp2: an erased module's name used only in annotations compiles as on main; control RED
        let ann = format!("from {m} import {n} as zz\nx: dict[str, zz] = {{}}\nprint(len(x))\n");
        let erased = m != "asyncio";
        assert_eq!(errors(&ann, None).is_empty(), erased, "{m}.{n}");
        assert!(refused(&ann, Some("comp2_check_at_import"), "LINC:A:"));
    }
    for (m, n) in [
        ("dataclasses", "field"),
        ("typing", "Optional"),
        ("typing", "Literal"),
        ("asyncio", "gather"),
    ] {
        assert!(
            errors(&format!("from {m} import {n}\n"), None).is_empty(),
            "{m}.{n}"
        );
    }
    assert!(refused(
        "from asyncio import gather\n",
        Some("comp1_drop_provided"),
        "LINC:A:asyncio.gather:"
    ));
}

#[test]
fn test_comp1_provided_tables_are_sorted_and_asyncio_is_the_shipped_file() {
    for m in ["asyncio", "dataclasses", "importlib", "typing"] {
        let v = crate::linc::from_import_provided(m).unwrap();
        assert!(v.windows(2).all(|w| w[0] < w[1]), "{m}");
    }
    let src = include_str!("../../../runtime/asyncio.js");
    let mut exports: Vec<&str> = src
        .lines()
        .filter_map(|l| {
            l.strip_prefix("export function ")
                .or_else(|| l.strip_prefix("export async function "))
        })
        .map(|l| l.split('(').next().unwrap().trim())
        .collect();
    exports.sort();
    assert_eq!(
        exports,
        crate::linc::from_import_provided("asyncio").unwrap()
    );
}
