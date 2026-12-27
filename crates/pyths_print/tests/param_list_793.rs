//! #793: the canonical printer writes the `/` and the bare `*` back, so a printed parameter list has the same kinds.

#[test]
fn a_parameter_list_round_trips_with_its_markers() {
    for list in [
        "a, /",
        "a, b=1, /, c=2",
        "a, /, *, k",
        "a, /, b, *c, k=1, **kw",
        "a, /, **kw",
        "a, *, k",
    ] {
        for src in [
            format!("def f({list}):\n    return a\n"),
            format!("g = lambda {list}: a\n"),
        ] {
            let once = pyths_print::canonicalize(&src).expect("parses");
            assert_eq!(once.trim_end(), src.trim_end());
        }
    }
}
