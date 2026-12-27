//! The validating decoder (the walker Lean L-U1 models, requirements §8): Unicode Table 3-7 acceptance AND rejection,
//! bound to Rust's `core::str::from_utf8` (itself Table 3-7) EXHAUSTIVELY over every byte string of length 1..=3 and
//! every 4-byte string with a 4-byte lead, plus the L-U1 witnesses and stub controls, the backward step, and the
//! rule that every string operation refuses ill-formed input.
use pyths_ucd::utf8::{decode_at, decode_before, fast_or_walk, walk, Decoder, Step};
use pyths_ucd::{CaseOp, Error, Form, UCD};

/// A short decode result without allocation (every probe is <= 4 bytes, so <= 4 code points).
type Short = Result<([u32; 4], usize), usize>;

/// The walker's verdict: the code points, or the offset of the first ill-formed sequence.
fn run_short(bs: &[u8]) -> Short {
    let (mut v, mut n) = ([0u32; 4], 0usize);
    match walk(bs, |_, cp| {
        v[n] = cp;
        n += 1;
        Ok(())
    }) {
        Ok(()) => Ok((v, n)),
        Err(Error::Utf8 { valid_up_to }) => Err(valid_up_to),
        Err(e) => panic!("{e:?}"),
    }
}

fn run(bs: &[u8]) -> Result<Vec<u32>, usize> {
    let mut v = Vec::new();
    match walk(bs, |_, cp| {
        v.push(cp);
        Ok(())
    }) {
        Ok(()) => Ok(v),
        Err(Error::Utf8 { valid_up_to }) => Err(valid_up_to),
        Err(e) => panic!("{e:?}"),
    }
}

/// The reference: Rust's own Table 3-7 validator.
fn reference(bs: &[u8]) -> Short {
    match std::str::from_utf8(bs) {
        Ok(s) => {
            let (mut v, mut n) = ([0u32; 4], 0usize);
            for c in s.chars() {
                v[n] = c as u32;
                n += 1;
            }
            Ok((v, n))
        }
        Err(e) => Err(e.valid_up_to()),
    }
}

/// Every byte string of length 1..=3 and every 4-byte string with lead F0..F7, against the reference; stops at
/// the first mismatch. Returns (strings checked, first mismatch).
fn exhaustive(dec: fn(&[u8]) -> Short) -> (usize, Option<Vec<u8>>) {
    let mut checked = 0usize;
    let mut probe = |bs: &[u8]| -> bool {
        checked += 1;
        dec(bs) != reference(bs)
    };
    // by length, so the first mismatch is the shortest one
    for a in 0..=255u8 {
        if probe(&[a]) {
            return (checked, Some(vec![a]));
        }
    }
    for a in 0..=255u8 {
        for b in 0..=255u8 {
            if probe(&[a, b]) {
                return (checked, Some(vec![a, b]));
            }
        }
    }
    for a in 0..=255u8 {
        for b in 0..=255u8 {
            for c in 0..=255u8 {
                if probe(&[a, b, c]) {
                    return (checked, Some(vec![a, b, c]));
                }
            }
        }
    }
    for a in 0xF0..=0xF7u8 {
        for b in 0..=255u8 {
            for c in 0..=255u8 {
                for d in 0..=255u8 {
                    if probe(&[a, b, c, d]) {
                        return (checked, Some(vec![a, b, c, d]));
                    }
                }
            }
        }
    }
    (checked, None)
}

#[test]
fn walker_is_table_3_7_on_every_short_byte_string() {
    let (n, first) = exhaustive(run_short);
    println!(
        "[utf8] {n} byte strings checked against core::str::from_utf8, first mismatch {first:x?}"
    );
    assert_eq!(first, None);
    assert_eq!(n, 256 + 256 * 256 + 256 * 256 * 256 + 8 * 256 * 256 * 256);
}

/// L-U1's stubs, refuted with the SAME comparison: a walker without the Table 3-7 second-byte bounds accepts the
/// overlong NUL `C0 80` (and `ED A0 80`, an encoded surrogate); the exhaustive check is RED on it.
#[test]
fn control_overlong_and_surrogate_accepting_walkers_are_red() {
    fn loose(bs: &[u8]) -> Short {
        // a test copy of the walker with the lead/second-byte bounds removed
        let (mut v, mut k, mut i) = ([0u32; 4], 0usize, 0usize);
        while i < bs.len() {
            let b = bs[i];
            let n = match b {
                0x00..=0x7F => 1,
                0xC0..=0xDF => 2,
                0xE0..=0xEF => 3,
                0xF0..=0xF7 => 4,
                _ => return Err(i),
            };
            if i + n > bs.len() || bs[i + 1..i + n].iter().any(|&c| c & 0xC0 != 0x80) {
                return Err(i);
            }
            let mut cp = if n == 1 {
                b as u32
            } else {
                (b as u32) & (0x7F >> n)
            };
            for &c in &bs[i + 1..i + n] {
                cp = (cp << 6) | (c & 0x3F) as u32;
            }
            v[k] = cp;
            k += 1;
            i += n;
        }
        Ok((v, k))
    }
    assert_eq!(loose(&[0xC0, 0x80]), Ok(([0, 0, 0, 0], 1)));
    assert_eq!(loose(&[0xED, 0xA0, 0x80]), Ok(([0xD800, 0, 0, 0], 1)));
    assert_eq!(run(&[0xC0, 0x80]), Err(0));
    assert_eq!(run(&[0xED, 0xA0, 0x80]), Err(0));
    let (_, first) = exhaustive(loose);
    assert_eq!(
        first,
        Some(vec![0xC0, 0x80]),
        "the loose walker must be RED, first on the overlong NUL"
    );
    println!("[utf8 control] loose walker: first mismatch {:x?}", first);
}

#[test]
fn l_u1_witnesses() {
    // byte-keyed stub witness: "É" = C3 89 is ONE cp (isalpha true), not two bytes
    assert_eq!(run("É".as_bytes()), Ok(vec![0xC9]));
    assert!(UCD.isalpha("É".as_bytes()).unwrap());
    // rejection: overlong, surrogate, above U+10FFFF, truncated, stray continuation
    for bad in [
        &[0xC0u8, 0x80][..],
        &[0xED, 0xA0, 0x80],
        &[0xF4, 0x90, 0x80, 0x80],
        &[0xE2, 0x82],
        &[0x80],
        &[0xFF],
    ] {
        assert!(run(bad).is_err(), "{bad:x?} must be rejected");
        assert!(std::str::from_utf8(bad).is_err());
    }
    // L-U1b SPOTs: a mixed buffer takes the walker, an ASCII one the fast branch; both equal the reference
    let mixed = [0x61, 0xC3, 0x89, 0x62, 0xF0, 0x9F, 0x98, 0x80];
    assert_eq!(run(&mixed), Ok(vec![0x61, 0xC9, 0x62, 0x1F600]));
    assert_eq!(pyths_ucd::ascii_flag(&mixed), 0);
    assert_eq!(pyths_ucd::ascii_flag(b"abc"), 1);
    let mut v = Vec::new();
    fast_or_walk(true, b"abc", |_, c| {
        v.push(c);
        Ok(())
    })
    .unwrap();
    assert_eq!(v, vec![0x61, 0x62, 0x63]);
    // the lying-flag stub: forcing the fast branch on "É" byte-keys it (2 cps): why the flag is computed, not supplied
    let mut w = Vec::new();
    fast_or_walk(true, "É".as_bytes(), |_, c| {
        w.push(c);
        Ok(())
    })
    .unwrap();
    assert_eq!(w, vec![0xC3, 0x89]);
}

#[test]
fn decoder_steps_and_the_backward_scan() {
    let mut d = Decoder::START;
    assert_eq!(d.push(0xE2), Step::More);
    assert_eq!(d.push(0x82), Step::More);
    assert_eq!(d.push(0xAC), Step::Emit(0x20AC));
    // backward step on every scalar value, after an ASCII and a 4-byte prefix
    for cp in (0..0x110000u32).filter(|c| !(0xD800..=0xDFFF).contains(c)) {
        let s = format!("a\u{10437}{}", char::from_u32(cp).unwrap());
        let b = s.as_bytes();
        let n = char::from_u32(cp).unwrap().len_utf8();
        assert_eq!(
            decode_before(b, b.len()),
            Some((cp, b.len() - n)),
            "U+{cp:04X}"
        );
        assert_eq!(decode_at(b, b.len() - n), Some((cp, n)));
        assert_eq!(decode_before(b, b.len() - n), Some((0x10437, 1)));
    }
    assert_eq!(decode_before(b"", 0), None);
}

/// Every string operation refuses ill-formed input loudly (a value is never computed from it).
#[test]
fn every_operation_refuses_ill_formed_utf8() {
    let bad: &[&[u8]] = &[
        b"a\xC0\x80",
        b"\xED\xA0\x80z",
        b"ok\xF4\x90\x80\x80",
        b"\xE2\x82",
        b"\x80",
        b"A\xCE\xA3\xFF",
    ];
    for &s in bad {
        let e =
            |r: Result<bool, Error>| assert!(matches!(r, Err(Error::Utf8 { .. })), "{s:x?}: {r:?}");
        e(UCD.isalpha(s));
        e(UCD.isdecimal(s));
        e(UCD.isdigit(s));
        e(UCD.isnumeric(s));
        e(UCD.isalnum(s));
        e(UCD.isspace(s));
        e(UCD.isupper(s));
        e(UCD.islower(s));
        e(UCD.istitle(s));
        e(UCD.isprintable(s));
        e(UCD.isidentifier(s));
        e(UCD.isascii(s));
        for op in [
            CaseOp::Lower,
            CaseOp::Upper,
            CaseOp::Casefold,
            CaseOp::Title,
            CaseOp::Capitalize,
            CaseOp::Swapcase,
        ] {
            assert!(
                matches!(UCD.case_len(op, s), Err(Error::Utf8 { .. })),
                "{op:?} {s:x?}"
            );
        }
        assert!(matches!(
            UCD.transform_numeric_len(s),
            Err(Error::Utf8 { .. })
        ));
        for f in [Form::Nfc, Form::Nfd, Form::Nfkc, Form::Nfkd] {
            assert!(matches!(UCD.nf_scratch_len(f, s), Err(Error::Utf8 { .. })));
        }
        assert!(
            UCD.strip_bounds(s).is_err()
                && UCD.lstrip_bounds(s).is_err()
                && UCD.rstrip_bounds(s).is_err()
        );
        assert!(UCD.split_whitespace(s).is_err() && UCD.splitlines(s).is_err());
    }
    // a predicate that is decided early still validates the rest ("a" is alpha, "1" is not, then garbage)
    assert!(matches!(
        UCD.isalpha(b"1\xFF"),
        Err(Error::Utf8 { valid_up_to: 1 })
    ));
}
