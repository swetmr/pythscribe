//! Native SPOTs of the R1 port (spec 25-09-26-lib-regex, plan R1 exit): the four evidence/r2 `CODE` rows and the
//! S-CL-B1 patterns pinned as literals (the live-oracle twin is tests/pythscribe/regex/test_sre_diff.py), the dump
//! text, the r3 numeric boundaries (MAXREPEAT, MAXGROUPS through the preset entry, 20-digit group references), the
//! depth bound (S-DEPTH: 300 compiles, 301 raises), the fallible-allocation path (`MemoryError`, never an abort),
//! and the fault list of a plain build (empty).
// std test tooling, never in the engine blob: clippy.toml's alloc bans bind the LIBRARY (V-S5 (1)).
#![allow(
    clippy::disallowed_types,
    clippy::disallowed_methods,
    clippy::disallowed_macros
)]
use pyths_sre::alloc::native::{Budget, SystemAlloc};
use pyths_sre::constants::*;
use pyths_sre::error::{Arg, ErrKind, Template};
use pyths_sre::{compiler, parser};
use std::cell::Cell;

fn cps(s: &str) -> Vec<u32> {
    s.chars().map(|c| c as u32).collect()
}

fn code_of(p: &str, flags: u32) -> Vec<u32> {
    let a = SystemAlloc;
    let c = compiler::compile(&a, &cps(p), flags).unwrap_or_else(|e| panic!("{p:?}: {e:?}"));
    let v = c.code.to_vec();
    drop(c);
    v
}

fn dump_of(p: &str, flags: u32) -> String {
    let a = SystemAlloc;
    let parsed = parser::parse(&a, &cps(p), flags).unwrap_or_else(|e| panic!("{p:?}: {e:?}"));
    let mut t = pyths_sre::text::Text::new(&a);
    parsed.p.dump(0, &mut t).unwrap();
    String::from_utf8(t.as_bytes().to_vec()).unwrap()
}

fn err_of(p: &str, flags: u32) -> pyths_sre::SreError {
    let a = SystemAlloc;
    let r = compiler::compile(&a, &cps(p), flags);
    let e = match &r {
        Ok(_) => panic!("{p:?} compiled"),
        Err(e) => *e,
    };
    drop(r);
    e
}

/// Decoded with a 256 MiB stack: the 300-deep patterns recurse as CPython's parser does.
fn on_big_stack<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> T {
    std::thread::Builder::new()
        .stack_size(256 << 20)
        .spawn(f)
        .unwrap()
        .join()
        .unwrap()
}

// ------------------------------------------------------------------ evidence/r2 CODE rows (CPython 3.14.7)
#[test]
fn code_rows_pinned_from_cpython_3_14_7() {
    // S-CL-B1 `ſ` under re.I: the IN_UNI_IGNORE casefix form
    assert_eq!(
        code_of("\u{17f}", SRE_FLAG_IGNORECASE),
        [
            INFO,
            4,
            0,
            1,
            1,
            IN_UNI_IGNORE,
            6,
            LITERAL,
            383,
            LITERAL,
            115,
            FAILURE,
            SUCCESS
        ]
    );
    assert_eq!(
        code_of("a|b", 0),
        [INFO, 8, 4, 1, 1, RANGE, 97, 98, FAILURE, IN, 5, RANGE, 97, 98, FAILURE, SUCCESS]
    );
    assert_eq!(
        code_of("(a)(?P<n>b)?\\1", 0),
        [
            INFO, 8, 1, 2, 3, 1, 0, 97, 0, MARK, 0, LITERAL, 97, MARK, 1, REPEAT, 9, 0, 1, MARK, 2,
            LITERAL, 98, MARK, 3, MAX_UNTIL, GROUPREF, 0, SUCCESS
        ]
    );
    assert_eq!(
        code_of("[^a-z\\d]", 0),
        [
            INFO,
            11,
            4,
            1,
            1,
            NEGATE,
            RANGE,
            97,
            122,
            CATEGORY,
            CATEGORY_UNI_DIGIT,
            FAILURE,
            IN,
            8,
            NEGATE,
            RANGE,
            97,
            122,
            CATEGORY,
            CATEGORY_UNI_DIGIT,
            FAILURE,
            SUCCESS
        ]
    );
    assert_eq!(
        code_of("(?<=(?>ab))c", 0),
        [
            INFO,
            4,
            0,
            1,
            1,
            ASSERT,
            10,
            2,
            ATOMIC_GROUP,
            6,
            LITERAL,
            97,
            LITERAL,
            98,
            SUCCESS,
            SUCCESS,
            LITERAL,
            99,
            SUCCESS
        ]
    );
    assert_eq!(
        code_of("a{2,5}?b+", SRE_FLAG_MULTILINE),
        [
            INFO,
            4,
            0,
            3,
            4294967295,
            MIN_REPEAT_ONE,
            6,
            2,
            5,
            LITERAL,
            97,
            SUCCESS,
            REPEAT_ONE,
            6,
            1,
            MAXREPEAT,
            LITERAL,
            98,
            SUCCESS,
            SUCCESS
        ]
    );
    assert_eq!(
        code_of("\\Z", 0),
        [INFO, 4, 0, 0, 0, AT, AT_END_STRING, SUCCESS]
    );
    assert_eq!(
        code_of("\\z", 0),
        [INFO, 4, 0, 0, 0, AT, AT_END_STRING, SUCCESS]
    );
}

/// S-CL-B1 `[℀-ℯ]` under re.I: a BIGCHARSET (4 blocks) whose charmap holds `k` (U+006B) because
/// `lower(U+212A KELVIN SIGN) == k` -- the C-4 class (the r1 range rule would emit RANGE_UNI_IGNORE instead).
#[test]
fn range_under_ignorecase_fills_the_charmap_with_the_lowered_members() {
    let c = code_of("[\u{2100}-\u{216f}]", SRE_FLAG_IGNORECASE);
    assert_eq!(
        &c[..9],
        &[INFO, 4, 0, 1, 1, IN_UNI_IGNORE, 100, BIGCHARSET, 4]
    );
    assert_eq!(c.len(), 5 + 1 + 100 + 1);
    // block map word 0: blocks for the first four 256-cp pages: 0, 1, 1, 2 -> little-endian 0x02010100
    assert_eq!(c[9], 33620224);
    // `k` = U+006B is in block 0 (page 0), word 3 bit 11
    let bits = &c[9 + 64..]; // block count at c[8], the 64 mapping words at c[9..73]
    assert_eq!(
        bits[3] & (1 << 11),
        1 << 11,
        "k (U+006B) must be in the charmap"
    );
    assert!(!c.contains(&RANGE_UNI_IGNORE));
}

#[test]
fn casefix_discriminators_of_the_r1_review() {
    // the 50-entry casefix table reaches `ı`/`i`, `ſ`/`s`, `µ`/`μ`
    assert_eq!(
        code_of("\u{131}", SRE_FLAG_IGNORECASE),
        [
            INFO,
            4,
            0,
            1,
            1,
            IN_UNI_IGNORE,
            6,
            LITERAL,
            305,
            LITERAL,
            105,
            FAILURE,
            SUCCESS
        ]
    );
    assert_eq!(
        code_of("\u{b5}", SRE_FLAG_IGNORECASE),
        [
            INFO,
            4,
            0,
            1,
            1,
            IN_UNI_IGNORE,
            6,
            LITERAL,
            181,
            LITERAL,
            956,
            FAILURE,
            SUCCESS
        ]
    );
    // an uncased literal under re.I stays a plain LITERAL (and is a literal prefix: INFO mask 0b11); a cased one
    // without fixes is LITERAL_UNI_IGNORE
    assert_eq!(
        code_of("1", SRE_FLAG_IGNORECASE),
        [INFO, 8, 3, 1, 1, 1, 1, 49, 0, LITERAL, 49, SUCCESS]
    );
    assert_eq!(
        code_of("\u{e9}", SRE_FLAG_IGNORECASE),
        [INFO, 4, 0, 1, 1, LITERAL_UNI_IGNORE, 233, SUCCESS]
    );
    // ASCII flag: the ascii triple (LITERAL_IGNORE)
    assert_eq!(
        code_of("A", SRE_FLAG_IGNORECASE | SRE_FLAG_ASCII),
        [INFO, 4, 0, 1, 1, LITERAL_IGNORE, 97, SUCCESS]
    );
}

// ------------------------------------------------------------------ dump
#[test]
fn dump_is_cpythons_text() {
    assert_eq!(dump_of("a|b", 0), "IN\n  LITERAL 97\n  LITERAL 98\n");
    assert_eq!(dump_of("\\Z", 0), "AT AT_END_STRING\n");
    assert_eq!(
        dump_of("(a)(?P<n>b)?\\1|(?:x)*", 0),
        "BRANCH\n  SUBPATTERN 1 0 0\n    LITERAL 97\n  MAX_REPEAT 0 1\n    SUBPATTERN 2 0 0\n      LITERAL 98\n  \
         GROUPREF 1\nOR\n  MAX_REPEAT 0 MAXREPEAT\n    LITERAL 120\n"
    );
    assert_eq!(
        dump_of("(a)?(?(1)b|c)", 0),
        "MAX_REPEAT 0 1\n  SUBPATTERN 1 0 0\n    LITERAL 97\nGROUPREF_EXISTS 1\n  LITERAL 98\nELSE\n  LITERAL 99\n"
    );
    assert_eq!(dump_of("(?!)", 0), "FAILURE\n");
    assert_eq!(
        dump_of("[^a-z\\d]", 0),
        "IN\n  NEGATE None\n  RANGE (97, 122)\n  CATEGORY CATEGORY_DIGIT\n"
    );
}

// ------------------------------------------------------------------ r3 boundaries (S-OVF, V-E1)
#[test]
fn repeat_bounds_at_maxrepeat_minus_one_exact_plus_one() {
    assert_eq!(
        code_of("a{4294967294}", 0)[5..8],
        [REPEAT_ONE, 6, 4294967294]
    );
    for p in [
        "a{4294967295}",
        "a{1,4294967295}",
        "a{4294967296}",
        "a{4294967295,}",
        "a{,4294967295}",
    ] {
        let e = err_of(p, 0);
        assert_eq!(
            (e.kind, e.template),
            (ErrKind::OverflowError, Template::RepetitionNumberTooLarge),
            "{p}"
        );
        assert_eq!(e.pos, None);
    }
}

#[test]
fn group_references_keep_their_full_digits() {
    let a = SystemAlloc;
    let e = compiler::compile(&a, &cps("(?(4294967296)b)"), 0)
        .err()
        .unwrap();
    assert_eq!(e.template, Template::InvalidGroupReference);
    assert_eq!(e.args(), &[Arg::Decimal(3, 13)]);
    assert_eq!(e.pos, Some(3));
    let e = compiler::compile(&a, &cps("(?(99999999999999999999)b)"), 0)
        .err()
        .unwrap();
    assert_eq!(e.args(), &[Arg::Decimal(3, 23)]);
    // templates: `\g<4294967296>` -> invalid group reference 4294967296 at position 3
    let t = parser::parse_template(&a, &cps("\\g<4294967296>"), 1, &[])
        .err()
        .unwrap();
    assert_eq!(
        (t.kind, t.template, t.pos),
        (
            ErrKind::PatternError,
            Template::InvalidGroupReference,
            Some(3)
        )
    );
    assert_eq!(t.args(), &[Arg::Decimal(3, 13)]);
}

#[test]
fn maxgroups_boundary_through_the_preset_counter() {
    let a = SystemAlloc;
    let m = MAXGROUPS as u32;
    // preset p closed groups: `(a)` opens group p+1 and the count becomes p+2; > MAXGROUPS is the error
    assert!(parser::parse_presetting_groups(&a, &cps("(a)"), 0, m - 3).is_ok());
    assert!(parser::parse_presetting_groups(&a, &cps("(a)"), 0, m - 2).is_ok());
    let e = parser::parse_presetting_groups(&a, &cps("(?P<n>a)"), 0, m - 1)
        .err()
        .unwrap();
    assert_eq!(
        (e.kind, e.template),
        (ErrKind::PatternError, Template::TooManyGroups)
    );
    assert_eq!(e.pos, Some(4)); // `source.error(err.msg, len(name) + 1)` after `>`: tell 6 - 2
    let e = parser::parse_presetting_groups(&a, &cps("(a)"), 0, m - 1)
        .err()
        .unwrap();
    assert_eq!(e.template, Template::TooManyGroups);
}

// ------------------------------------------------------------------ S-DEPTH (requirements 4.2.1)
#[test]
fn depth_300_compiles_and_301_raises_recursion_error() {
    on_big_stack(|| {
        let a = SystemAlloc;
        for (open, close) in [
            ("(?:", ")"),
            ("(?<=", ")"),
            ("(?:", ")*"),
            ("(a)(?(1)", ")"),
        ] {
            let ok = format!("{}a{}", open.repeat(300), close.repeat(300));
            let too_deep = format!("{}a{}", open.repeat(301), close.repeat(301));
            assert!(
                compiler::compile(&a, &cps(&ok), 0).is_ok(),
                "300 levels of {open}"
            );
            let e = compiler::compile(&a, &cps(&too_deep), 0).err().unwrap();
            assert_eq!(
                (e.kind, e.template),
                (ErrKind::RecursionError, Template::MaximumRecursionDepth),
                "301 levels of {open}"
            );
        }
    });
}

// ------------------------------------------------------------------ fallible allocation (requirements 4.2.5)
#[test]
fn allocation_failure_is_memory_error_not_an_abort() {
    let budget = Budget {
        budget: Cell::new(64),
    };
    let e = compiler::compile(
        &budget,
        &cps("[\u{100}-\u{2000}](a|b|c)+"),
        SRE_FLAG_IGNORECASE,
    )
    .err()
    .unwrap();
    assert_eq!(
        (e.kind, e.template),
        (ErrKind::MemoryError, Template::MemoryExhausted)
    );
    // and with a large budget the same pattern compiles
    let big = Budget {
        budget: Cell::new(1 << 24),
    };
    assert!(compiler::compile(
        &big,
        &cps("[\u{100}-\u{2000}](a|b|c)+"),
        SRE_FLAG_IGNORECASE
    )
    .is_ok());
}

// ------------------------------------------------------------------ errors are structured, positions are CPython's
#[test]
fn structured_errors_carry_cpythons_position_and_spans() {
    let e = err_of("[b-a]", 0);
    assert_eq!((e.template, e.pos), (Template::BadCharacterRange, Some(1)));
    assert_eq!(e.args(), &[Arg::Span(1, 2), Arg::Span(3, 4)]);
    let e = err_of("(?P<a>x)(?P<a>y)", 0);
    assert_eq!(e.template, Template::RedefinitionOfGroupName);
    assert_eq!(e.args(), &[Arg::Span(12, 13), Arg::Int(2), Arg::Int(1)]);
    assert_eq!(e.pos, Some(12));
    let e = err_of("a\n(", 0);
    assert_eq!((e.pos, e.lineno, e.colno), (Some(2), Some(2), Some(1)));
    let e = err_of("\\N{EM DASH}", 0);
    assert_eq!(
        (e.kind, e.template),
        (ErrKind::NotImplementedError, Template::RefusedNamedEscape)
    );
    let e = err_of("a", SRE_FLAG_LOCALE);
    assert_eq!(
        (e.kind, e.template),
        (ErrKind::ValueError, Template::LocaleWithStrPattern)
    );
}

#[test]
fn a_plain_build_carries_no_fault() {
    assert!(
        pyths_sre::faults::FAULTS.is_empty(),
        "{:?}",
        pyths_sre::faults::FAULTS
    );
}
