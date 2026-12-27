//! #601: a list element is a reference (CPython `Objects/listobject.c`: `list_subscript`,
//! `listiter_next` and `list_contains` hand out the element object itself), so the write-back walk
//! may admit an element read only when the element cannot be mutated through it.
//!
//! The corpus `fixtures/list_element_601.json` (generated, not hand-edited) holds element
//! annotations x access forms, each with the params CPython 3.14.7 mutated and the base revision's
//! verdict. The gates, each with its paired control:
//!   * soundness: every CPython mutation is covered by head's verdict (`Err` covers every tracked
//!     param, `Ok` covers `written`); control: the `element_reads_trusted` plant is unsound;
//!   * compatibility: on deep-immutable element annotations head's verdict equals the base's,
//!     except the rows the fixture lists as intended (an untracked `typing.List` spelling);
//!     control: a planted verdict change is caught;
//!   * the original pin and the shapes of every annotation spelling.

use std::collections::BTreeSet;

use pyths_hir::wasm_analysis::final_module_bindings;
use pyths_hir::wasm_analysis::list_params::analyse_list_params_with_faults;
use pyths_hir::{
    analyse_list_params, element_shape, ElementShape, EscapeClass, ListParamAnalysis,
    MutatesFaults, MutatesRow,
};
use pyths_syntax::ast::StmtKind;
use serde_json::{json, Value};

fn analyse(src: &str, faults: MutatesFaults) -> ListParamAnalysis {
    let module = pyths_parser::parse(src).expect("parses");
    let shadow = final_module_bindings(&module);
    let (params, body) = module
        .body
        .iter()
        .rev()
        .find_map(|s| match &s.kind {
            StmtKind::FuncDef {
                name, params, body, ..
            } if name == "k" => Some((params, body)),
            _ => None,
        })
        .expect("def k");
    if faults == MutatesFaults::default() {
        analyse_list_params(params, body, &shadow)
    } else {
        analyse_list_params_with_faults(params, body, &shadow, faults)
    }
}

fn verdict_json(a: &ListParamAnalysis) -> Value {
    let (ok, class, subject) = match &a.verdict {
        Ok(()) => (true, None, None),
        Err(r) => (false, Some(r.class.as_str()), Some(r.subject.clone())),
    };
    json!({"ok": ok, "class": class, "subject": subject,
           "written": a.written.iter().collect::<Vec<_>>(),
           "all_idx": a.all_idx.iter().collect::<Vec<_>>()})
}

fn corpus() -> Vec<Value> {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/list_element_601.json"
    );
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    doc["rows"].as_array().unwrap().clone()
}

fn idx(v: &Value) -> BTreeSet<u64> {
    v.as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_u64().unwrap())
        .collect()
}

/// The rows whose observed CPython mutation the verdict does not cover.
fn unsound(rows: &[Value], faults: MutatesFaults) -> Vec<String> {
    rows.iter()
        .filter(|r| {
            let v = verdict_json(&analyse(r["source"].as_str().unwrap(), faults));
            let covered = if v["ok"].as_bool().unwrap() {
                idx(&v["written"])
            } else {
                idx(&v["all_idx"])
            };
            !idx(&r["cpython"]["mutated"]).is_subset(&covered)
        })
        .map(|r| r["id"].as_str().unwrap().to_string())
        .collect()
}

/// The deep-immutable rows whose verdict differs from the base's, minus the intended changes.
/// `typing.List[...]` was untracked on the base (`mentions_sequence` saw no `List` name), so a
/// mutation of the whole list (`p *= 2`) went unreported there: tracking it is the fix.
fn compat_changes(rows: &[Value], head: impl Fn(&Value) -> Value) -> Vec<String> {
    rows.iter()
        .filter(|r| r["group"] == "imm")
        .filter(|r| {
            !r["annotation"]
                .as_str()
                .unwrap()
                .starts_with("typing.List[")
        })
        .filter(|r| head(r) != r["main"])
        .map(|r| r["id"].as_str().unwrap().to_string())
        .collect()
}

#[test]
fn test_list_element_corpus_is_sound() {
    let rows = corpus();
    assert!(rows.len() >= 1500, "the corpus shrank: {}", rows.len());
    let mutating = rows
        .iter()
        .filter(|r| r["group"] == "mutable" && !idx(&r["cpython"]["mutated"]).is_empty())
        .count();
    assert!(mutating >= 300, "too few mutating rows: {mutating}");
    let bad = unsound(&rows, MutatesFaults::default());
    assert!(bad.is_empty(), "head misses a CPython mutation: {bad:?}");
}

#[test]
fn test_list_element_control_trusted_elements_is_unsound() {
    let rows = corpus();
    let plant = MutatesFaults {
        element_reads_trusted: true,
        ..Default::default()
    };
    let bad = unsound(&rows, plant);
    // every form the issue names goes RED under the plant
    for want in [
        "nested/alias_write",
        "nested/for_iter_write",
        "nested/elem_method",
        "nested/membership_hook",
        "nested/iter_sentinel",
        "nested/isinstance_hook",
    ] {
        assert!(
            bad.iter().any(|b| b == want),
            "plant not RED on {want}: {bad:?}"
        );
    }
}

#[test]
fn test_list_element_scalar_verdicts_equal_base() {
    let rows = corpus();
    let changed = compat_changes(&rows, |r| {
        verdict_json(&analyse(
            r["source"].as_str().unwrap(),
            MutatesFaults::default(),
        ))
    });
    assert!(
        changed.is_empty(),
        "deep-immutable verdicts changed vs the base: {changed:?}"
    );
    // the intended typing.List rows: tracked now, and every one of their mutations covered
    let typing_rows = rows
        .iter()
        .filter(|r| r["annotation"] == "typing.List[int]")
        .count();
    assert_eq!(typing_rows, 49);
}

#[test]
fn test_list_element_control_compat_catches_a_change() {
    let rows = corpus();
    // plant: report every row as escaping (a sound but imprecise walk); the gate must see it
    let changed = compat_changes(&rows, |r| {
        let mut v = r["main"].clone();
        v["ok"] = json!(false);
        v
    });
    assert!(
        changed.len() > 100,
        "compat control stayed green: {}",
        changed.len()
    );
}

/// Precision SPOTs: reads CPython proves harmless keep main's narrowing on a nested list (a widened
/// admission needs them), with the write recorded where there is one.
#[test]
fn test_list_element_nested_precision_rows() {
    let rows = corpus();
    for (id, written) in [
        ("nested/chain_read", vec![]),
        ("nested/len", vec![]),
        ("nested/bool", vec![]),
        ("nested/inner_slice_write", vec![]),
        ("nested/chain_write", vec![0]),
        ("nested/chain_write_then_read", vec![0]),
        ("nested/elem_index_q", vec![1]),
    ] {
        let r = rows.iter().find(|r| r["id"] == id).expect(id);
        assert!(
            r["cpython"]["mutated"].as_array().unwrap().len() <= written.len(),
            "{id}"
        );
        let a = analyse(r["source"].as_str().unwrap(), MutatesFaults::default());
        assert_eq!(a.verdict, Ok(()), "{id} lost its narrowing");
        assert_eq!(a.written.into_iter().collect::<Vec<_>>(), written, "{id}");
    }
}

#[test]
fn test_list_element_original_pin_is_alias() {
    let src = "def k(grid: list[list[int]], i: int, j: int, v: int) -> int:\n    row = grid[i]\n    row[j] = v\n    return 0\n";
    let a = analyse(src, MutatesFaults::default());
    let r = a
        .verdict
        .clone()
        .expect_err("the element alias must escape");
    assert_eq!((r.class, r.subject.as_str()), (EscapeClass::Alias, "grid"));
    // the composed row: every list param is written back, with the reason
    let row = MutatesRow::compose(&a);
    assert_eq!(row.mutates, vec![0]);
    assert!(row
        .mutates_reason
        .as_deref()
        .unwrap()
        .starts_with("Alias: list parameter `grid`"));
    // the same kernel over a scalar list keeps main's narrowing
    let scalar = "def k(grid: list[int], i: int, j: int, v: int) -> int:\n    row = grid[i]\n    return row\n";
    assert_eq!(analyse(scalar, MutatesFaults::default()).verdict, Ok(()));
}

fn shape(ann: &str) -> ElementShape {
    let src = format!("from typing import List, Tuple, Optional, Union, FrozenSet\nimport typing\ndef k(p: {ann}) -> int:\n    return 0\n");
    let module = pyths_parser::parse(&src).expect("parses");
    let shadow = final_module_bindings(&module);
    let StmtKind::FuncDef { params, .. } = &module.body.last().unwrap().kind else {
        unreachable!()
    };
    element_shape(params[0].annotation.as_deref().unwrap(), &shadow)
}

#[test]
fn test_list_element_shapes_of_every_spelling() {
    use ElementShape::*;
    let l = |e: ElementShape| List(Box::new(e));
    for (ann, want) in [
        ("list[int]", l(Imm)),
        ("list[int | float]", l(Imm)),
        ("list[Union[int, float]]", l(Imm)),
        ("list[Optional[int]]", l(Imm)),
        ("list[tuple[int, ...]]", l(Imm)),
        ("list[Tuple[int, ...]]", l(Imm)),
        ("list[tuple[()]]", l(Imm)),
        ("list[typing.Tuple[int, str]]", l(Imm)),
        ("list[frozenset[int]]", l(Imm)),
        ("list[int] | None", l(Imm)),
        ("Optional[list[int]]", l(Imm)),
        ("typing.List[int]", l(Imm)),
        ("list[list[int]]", l(l(Imm))),
        ("List[List[int]]", l(l(Imm))),
        ("typing.List[list[int]]", l(l(Imm))),
        ("list[list[int]] | None", l(l(Imm))),
        ("Optional[list[list[int]]]", l(l(Imm))),
        ("list[list[int]] | list[int]", l(Opaque)),
        ("list[int] | int", Opaque),
        ("list[int | list[int]]", l(Opaque)),
        ("list[tuple]", l(Opaque)),
        ("list[tuple[list[int], int]]", l(Opaque)),
        ("list", l(Opaque)),
        ("list[\"Row\"]", l(Opaque)),
        ("Array[float64]", Array(1)),
        ("Array[float64, 1]", Array(1)),
        ("Array[float64, 2]", Array(2)),
    ] {
        assert_eq!(shape(ann), want, "{ann}");
    }
}

#[test]
fn test_list_element_shadowed_element_name_is_opaque() {
    // a module binding of `int` (a mutable user class) makes `list[int]` unprovable
    let src =
        "class int:\n    pass\ndef k(p: list[int], i: int) -> int:\n    row = p[i]\n    return 0\n";
    let r = analyse(src, MutatesFaults::default())
        .verdict
        .expect_err("escapes");
    assert_eq!((r.class, r.subject.as_str()), (EscapeClass::Alias, "p"));
    // control: without the binding the same read is a value read
    let clean = "def k(p: list[int], i: int) -> int:\n    row = p[i]\n    return 0\n";
    assert_eq!(analyse(clean, MutatesFaults::default()).verdict, Ok(()));
}

#[test]
fn test_list_element_array_rows_are_views() {
    let k = |body: &str| {
        let src = format!(
            "def k(a: Array[float64, 2], i: int, j: int, v: float) -> int:\n{body}    return 0\n"
        );
        analyse(&src, MutatesFaults::default())
    };
    // a bare row of a 2-D array is a view of the caller's buffer
    let r = k("    row = a[i]\n    row[j] = v\n")
        .verdict
        .expect_err("row view escapes");
    assert_eq!(r.class, EscapeClass::Alias);
    assert!(k("    for row in a:\n        row[j] = v\n")
        .verdict
        .is_err());
    assert!(
        k("    x = a[i][1:2]\n").verdict.is_err(),
        "a slice of an array is a view"
    );
    // full element access is a value read, the write is recorded
    let a = k("    a[i, j] = v + a[i][j] + a[i, j]\n    x = len(a) + a.shape[0]\n");
    assert_eq!(
        (a.verdict, a.written.into_iter().collect::<Vec<_>>()),
        (Ok(()), vec![0])
    );
}
