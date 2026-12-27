//! #793: the parameter list of a `def` and of a `lambda` is read by ONE parser. The kind of every parameter is in the
//! tree, and every list CPython 3.14's compiler refuses (`Grammar/python.gram` `invalid_parameters`,
//! `invalid_lambda_parameters`; `Python/symtable.c:symtable_add_def_helper`) is refused with `[parameter-list]`.

use pyths_syntax::ast::{ExprKind, Param, StmtKind};

/// `a!` positional-only, `a` either way, `a=` with a default, `*a`, `a^` keyword-only, `**a`.
fn kinds(params: &[Param]) -> String {
    let one = |p: &Param| {
        format!(
            "{}{}{}{}{}",
            if p.is_args {
                "*"
            } else if p.is_kwargs {
                "**"
            } else {
                ""
            },
            p.name,
            if p.default.is_some() { "=" } else { "" },
            if p.pos_only { "!" } else { "" },
            if p.kw_only { "^" } else { "" },
        )
    };
    params.iter().map(one).collect::<Vec<_>>().join(" ")
}

/// The kinds `list` gets in a `def`, which must be the kinds it gets in a `lambda`.
fn parsed(list: &str) -> Result<String, String> {
    let def = pyths_parser::parse(&format!("def f({list}):\n    pass\n")).map(|m| {
        match &m.body[0].kind {
            StmtKind::FuncDef { params, .. } => kinds(params),
            other => panic!("{other:?}"),
        }
    });
    let lam =
        pyths_parser::parse(&format!("g = lambda {list}: 0\n")).map(|m| match &m.body[0].kind {
            StmtKind::Assign { value, .. } => match &value.kind {
                ExprKind::Lambda { params, .. } => kinds(params),
                other => panic!("{other:?}"),
            },
            other => panic!("{other:?}"),
        });
    let (def, lam) = (
        def.map_err(|e| e[0].message.clone()),
        lam.map_err(|e| e[0].message.clone()),
    );
    assert_eq!(def, lam, "a def and a lambda read `{list}` differently");
    def
}

#[test]
fn every_parameter_keeps_its_kind() {
    for (list, want) in [
        ("", ""),
        ("a", "a"),
        ("a, /", "a!"),
        ("a, b, /", "a! b!"),
        ("a, /,", "a!"),
        ("a, /, b", "a! b"),
        ("a, b=1, /, c=2", "a! b=! c="),
        ("a, /, *, k", "a! k^"),
        ("a, /, b, *c, k=1, **kw", "a! b *c k=^ **kw"),
        ("a, /, **kw", "a! **kw"),
        ("*, k, j=1", "k^ j=^"),
        ("*, k, **kw,", "k^ **kw"),
        ("a=1, *, k", "a= k^"),
        ("*a, k", "*a k^"),
    ] {
        assert_eq!(parsed(list).as_deref(), Ok(want), "`{list}`");
    }
}

#[test]
fn every_list_cpython_refuses_is_refused_with_the_key() {
    for (list, says) in [
        ("/", "at least one parameter must precede `/`"),
        ("/, a", "at least one parameter must precede `/`"),
        ("a, /, b, /", "`/` may appear only once"),
        ("a, /, /", "`/` may appear only once"),
        ("*a, /", "`/` must be ahead of `*`"),
        ("*, k, /", "`/` must be ahead of `*`"),
        ("a, *, /, k", "`/` must be ahead of `*`"),
        ("*", "named parameters must follow a bare `*`"),
        ("a, *", "named parameters must follow a bare `*`"),
        ("*,", "named parameters must follow a bare `*`"),
        ("*, **kw", "named parameters must follow a bare `*`"),
        ("*a, *b", "`*` may appear only once"),
        ("*a, *, k", "`*` may appear only once"),
        ("*, k, *a", "`*` may appear only once"),
        ("**kw, a", "after **kwargs"),
        ("**kw, *a", "after **kwargs"),
        ("**kw, /", "after **kwargs"),
        ("**kw, **kx", "after **kwargs"),
        ("*a=1", "cannot have a default value"),
        ("**kw=1", "cannot have a default value"),
        (
            "a=1, b",
            "non-default parameter follows a default parameter",
        ),
        (
            "a=1, /, b",
            "non-default parameter follows a default parameter",
        ),
        ("a, a", "duplicate parameter 'a'"),
        ("a, /, a", "duplicate parameter 'a'"),
        ("a, *a", "duplicate parameter 'a'"),
        ("a, *, a", "duplicate parameter 'a'"),
        ("a, **a", "duplicate parameter 'a'"),
    ] {
        let e = parsed(list).expect_err(list);
        assert!(
            e.contains(says) && e.ends_with(&format!("[{}]", pyths_parser::parser::PARAM_LIST_KEY)),
            "`{list}`: {e}"
        );
    }
}

/// `Python/codegen.c:codegen_validate_keywords`: a call (and a class statement is refused already) that gives one
/// keyword twice.
#[test]
fn a_repeated_keyword_is_refused_with_the_key() {
    for src in [
        "f(a=1, a=2)\n",
        "f(a=1, b=2, **m, a=3)\n",
        "o.m(1, k=1, k=1)\n",
    ] {
        let e = pyths_parser::parse(src).expect_err(src)[0].message.clone();
        assert!(
            e.contains("keyword argument repeated: ")
                && e.ends_with(&format!("[{}]", pyths_parser::parser::KEYWORD_REPEATED_KEY)),
            "{src}: {e}"
        );
    }
    for src in ["f(a=1, b=2)\n", "f(**m, **m)\n", "f(a=g(a=1))\n"] {
        assert!(pyths_parser::parse(src).is_ok(), "{src}");
    }
}
