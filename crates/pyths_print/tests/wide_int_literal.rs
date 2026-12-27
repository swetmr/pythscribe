//! I3 (spec 15-10-26-lib-bigint-completion, V-B1): the canonical printer keeps a wide literal exact.

/// I3 (spec 15-10-26-lib-bigint-completion, V-B1): a literal wider than i128 survives the canonical
/// printer EXACTLY (every lexical form keeps its value) and re-parses to the same text.
#[test]
fn wide_int_literal_round_trips_through_the_printer() {
    let bin = format!("0b1{}", "0".repeat(140)); // 2**140
    let src = format!(
        "x = 123456789012345678901234567890123456789012345678901234567890\ny = -0x_ffff_ffff_ffff_ffff_ffff_ffff_ffff_ffff_ffff_ffff\ndef f(a={bin}):\n    return a\n"
    );
    let once = pyths_print::canonicalize(&src).expect("parses");
    assert!(
        once.contains("123456789012345678901234567890123456789012345678901234567890"),
        "{once}"
    );
    assert!(
        once.contains("1461501637330902918203684832716283019655932542975"),
        "{once}"
    );
    assert!(
        once.contains("1393796574908163946345982392040522594123776"),
        "{once}"
    );
    let twice = pyths_print::canonicalize(&once).expect("re-parses");
    assert_eq!(once, twice, "the canonical form is a fixed point");
}
