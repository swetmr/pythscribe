//! #529 item 1: `from __future__ import …` is a compile-time DIRECTIVE.
//!
//! The parser is the ONE authority: it validates the directive exactly like CPython 3.14
//! (feature names from `__future__.all_feature_names`, `braces` → "not a chance", the
//! beginning-of-file rule — only the module docstring and other future imports may precede
//! it; never inside any suite) and `pyths_parser::parse` DROPS it from the module body, so
//! no backend can lower a `__future__` "module" import. `parse_lossless` keeps it for the
//! canonical printer.
//!
//! Every accepted/refused shape below is pinned against CPython 3.14.7 (`compile(src,
//! '<s>', 'exec')` — the messages are CPython's `SyntaxError.msg`). Paired negative control:
//! at the base commit e8708636 every REFUSED row compiled cleanly (the parser had no
//! `__future__` rule) and every ACCEPTED row kept an `ImportFrom { module: "__future__" }`
//! in `parse()`'s body — the mutation drill in
//! `tests/differential/loud_529/evidence/mutation-drills.txt` re-derives both REDs.

use pyths_parser::{parse, parse_lossless};
use pyths_syntax::ast::StmtKind;

fn has_future(m: &pyths_syntax::ast::Module) -> bool {
    m.body.iter().any(
        |s| matches!(&s.kind, StmtKind::ImportFrom { module, level: 0, .. } if module == "__future__"),
    )
}

/// (source, CPython 3.14.7 verdict: Ok or the SyntaxError message).
const TABLE: &[(&str, Result<(), &str>)] = &[
    ("from __future__ import annotations\n", Ok(())),
    ("\"\"\"doc\"\"\"\nfrom __future__ import annotations\nfrom __future__ import division\nx = 1\n", Ok(())),
    ("from __future__ import (annotations, division,)\n", Ok(())),
    ("from __future__ import annotations as a\n", Ok(())),
    ("# c\n\nfrom __future__ import annotations\n", Ok(())),
    ("from __future__ import annotations; from __future__ import division\n", Ok(())),
    ("'a' 'b'\nfrom __future__ import annotations\n", Ok(())),
    (
        "from __future__ import nested_scopes, generators, division, absolute_import, with_statement, print_function, unicode_literals, generator_stop, annotations\n",
        Ok(()),
    ),
    // `from .__future__ import x` is an ordinary RELATIVE import (not a directive).
    ("from .__future__ import annotations\n", Ok(())),
    ("from __future__ import foo\n", Err("future feature foo is not defined")),
    ("from __future__ import *\n", Err("future feature * is not defined")),
    ("from __future__ import braces\n", Err("not a chance")),
    ("from __future__ import nested_scopes, foo\n", Err("future feature foo is not defined")),
    ("x = 1\nfrom __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("import os\nfrom __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("x = 1; from __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("def f():\n    from __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("if True:\n    from __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("if True: from __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("class C:\n    from __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("f'x'\nfrom __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("b'x'\nfrom __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
    ("'''d'''\n'''e'''\nfrom __future__ import annotations\n", Err("from __future__ imports must occur at the beginning of the file")),
];

#[test]
fn future_directive_validation_matches_cpython_3_14() {
    let mut bad = Vec::new();
    for (src, want) in TABLE {
        match (parse(src), want) {
            (Ok(_), Ok(())) => {}
            (Err(errs), Err(msg)) if errs.iter().any(|e| e.message == *msg) => {}
            (got, _) => bad.push(format!(
                "{src:?}: want {want:?}, got {:?}",
                got.map(|_| ())
                    .map_err(|e| e.into_iter().map(|e| e.message).collect::<Vec<_>>())
            )),
        }
    }
    assert!(
        bad.is_empty(),
        "future-directive verdicts diverge from CPython 3.14:\n{}",
        bad.join("\n")
    );
}

#[test]
fn parse_drops_the_directive_parse_lossless_keeps_it() {
    let src = "\"\"\"doc\"\"\"\nfrom __future__ import annotations\nfrom __future__ import (division,)\nx: int = 1\n";
    let m = parse(src).expect("valid");
    assert!(
        !has_future(&m),
        "parse() must drop every `from __future__` directive"
    );
    assert_eq!(
        m.body.len(),
        2,
        "docstring + the annotated assignment remain"
    );
    let l = parse_lossless(src).expect("valid");
    assert!(has_future(&l), "parse_lossless() must keep the directives");
    assert_eq!(l.body.len(), 4);
    // The relative lookalike is a real import and stays in BOTH.
    let rel = parse("from .__future__ import annotations\n").expect("valid");
    assert!(matches!(
        &rel.body[0].kind,
        StmtKind::ImportFrom { level: 1, .. }
    ));
}

#[test]
fn barry_as_flufl_is_refused_loudly() {
    // Valid in CPython (it swaps the `!=` grammar for `<>`), which PythScribe does not
    // implement — a LOUD refusal, never a compile under the wrong grammar.
    let errs = parse("from __future__ import barry_as_FLUFL\n").expect_err("refused");
    assert!(
        errs.iter()
            .any(|e| e.message.contains("barry_as_FLUFL is not supported")),
        "{errs:?}"
    );
}
