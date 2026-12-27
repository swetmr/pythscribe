//! The `\N{name}` lookup of the str-literal decoder: the names CPython 3.14.7 (Unicode 16.0.0)
//! accepts in a named escape (`Objects/unicodeobject.c:_PyUnicode_DecodeUnicodeEscapeInternal2`,
//! `case 'N'`, through `Modules/unicodedata.c:_getcode` with named sequences excluded).
//!
//! `unicode_names.txt` is GENERATED from the oracle by `crates/pyths_lexer/gen_unicode_names.py` (`--check`
//! compares it): the algorithmic families (`<PREFIX>-<HEX>`, with the code-point ranges the oracle
//! accepts), then every other name and name alias, sorted and front-coded. The Hangul syllable
//! names are algorithmic here, as in CPython (`find_syllable`).

use std::collections::HashMap;
use std::sync::OnceLock;

const TABLE: &str = include_str!("unicode_names.txt");

struct Names {
    families: Vec<(&'static str, Vec<(u32, u32)>)>,
    names: HashMap<String, u32>,
}

fn names() -> &'static Names {
    static NAMES: OnceLock<Names> = OnceLock::new();
    NAMES.get_or_init(|| {
        let mut lines = TABLE.lines();
        let count: usize = lines
            .next()
            .and_then(|l| l.strip_prefix("families "))
            .and_then(|n| n.parse().ok())
            .expect("unicode_names.txt: the `families <n>` header");
        let families = lines
            .by_ref()
            .take(count)
            .map(|l| {
                let (prefix, ranges) = l.split_once('\t').expect("a family line");
                let ranges = ranges
                    .split(',')
                    .map(|r| {
                        let (lo, hi) = r.split_once('-').expect("a range");
                        (hex(lo), hex(hi))
                    })
                    .collect();
                (prefix, ranges)
            })
            .collect();
        let mut names = HashMap::new();
        let mut prev = String::new();
        for l in lines {
            let (body, cp) = l.split_once('\t').expect("a name line");
            let shared = (body.as_bytes()[0] - 32) as usize;
            let mut name = String::with_capacity(shared + body.len());
            name.push_str(&prev[..shared]);
            name.push_str(&body[1..]);
            names.insert(name.clone(), hex(cp));
            prev = name;
        }
        Names { families, names }
    })
}

fn hex(s: &str) -> u32 {
    u32::from_str_radix(s, 16).expect("a hex code point")
}

/// The Hangul jamo short names (`Modules/unicodedata.c:hangul_syllables`: initial, medial, final).
const JAMO_L: [&str; 19] = [
    "G", "GG", "N", "D", "DD", "R", "M", "B", "BB", "S", "SS", "", "J", "JJ", "C", "K", "T", "P",
    "H",
];
const JAMO_V: [&str; 21] = [
    "A", "AE", "YA", "YAE", "EO", "E", "YEO", "YE", "O", "WA", "WAE", "OE", "YO", "U", "WEO", "WE",
    "WI", "YU", "EU", "YI", "I",
];
const JAMO_T: [&str; 28] = [
    "", "G", "GG", "GS", "N", "NJ", "NH", "D", "L", "LG", "LM", "LB", "LS", "LT", "LP", "LH", "M",
    "B", "BS", "S", "SS", "NG", "J", "C", "K", "T", "P", "H",
];

/// `Modules/unicodedata.c:find_syllable`: the LONGEST entry of `column` that starts `s` (its index
/// and length), or `None` (an empty entry matches with length 0).
fn find_syllable(s: &str, column: &[&str]) -> Option<(usize, usize)> {
    let mut best: Option<(usize, usize)> = None;
    for (i, j) in column.iter().enumerate() {
        if best.is_some_and(|(_, len)| j.len() <= len) {
            continue;
        }
        if s.starts_with(j) {
            best = Some((i, j.len()));
        }
    }
    best
}

/// The code point CPython's `\N{name}` gives `name` (the text between the braces), or `None` for
/// an unknown name. The name is compared after ASCII upper-casing (`_cmpname`: `Py_TOUPPER`), so
/// `\N{bullet}` is U+2022; nothing else is normalised (no space or hyphen folding).
pub fn lookup(name: &str) -> Option<char> {
    if !name.is_ascii() {
        return None; // every Unicode name is ASCII, and `Py_TOUPPER` changes no other byte
    }
    let name = name.to_ascii_uppercase();
    if let Some(rest) = name.strip_prefix("HANGUL SYLLABLE ") {
        let (l, n1) = find_syllable(rest, &JAMO_L)?;
        let (v, n2) = find_syllable(&rest[n1..], &JAMO_V)?;
        let (t, n3) = find_syllable(&rest[n1 + n2..], &JAMO_T)?;
        if n1 + n2 + n3 != rest.len() {
            return None;
        }
        return char::from_u32(0xAC00 + ((l * 21 + v) * 28 + t) as u32);
    }
    let table = names();
    if let Some(&cp) = table.names.get(&name) {
        return char::from_u32(cp);
    }
    let (prefix, digits) = name.rsplit_once('-')?;
    let (_, ranges) = table.families.iter().find(|(p, _)| *p == prefix)?;
    let cp = u32::from_str_radix(digits, 16).ok()?;
    // the name spells the code point exactly as CPython prints it (`%X`: no sign, no leading zero)
    if format!("{cp:X}") != digits || !ranges.iter().any(|&(lo, hi)| (lo..=hi).contains(&cp)) {
        return None;
    }
    char::from_u32(cp)
}

#[cfg(test)]
mod tests {
    use super::lookup;

    #[test]
    fn test_named_escape_lookup_spots() {
        for (name, cp) in [
            ("BULLET", 0x2022),
            ("bullet", 0x2022),
            ("LINE FEED", 0x0A),
            ("BOM", 0xFEFF),
            ("NULL", 0x00),
            ("HANGUL SYLLABLE GA", 0xAC00),
            ("hangul syllable hih", 0xD7A3),
            ("CJK UNIFIED IDEOGRAPH-4E00", 0x4E00),
            ("cjk unified ideograph-4e00", 0x4E00),
            ("TANGUT IDEOGRAPH-17000", 0x17000),
            ("TANGUT COMPONENT-001", 0x18800),
        ] {
            assert_eq!(lookup(name), char::from_u32(cp), "{name}");
        }
        for name in [
            "",
            " BULLET",
            "BULLET ",
            "BULLE\u{17f}",
            "CJK UNIFIED IDEOGRAPH-04E00",
            "CJK UNIFIED IDEOGRAPH-+4E00",
            "TANGUT IDEOGRAPH-18800",
            "HANGUL SYLLABLE",
            "HANGUL SYLLABLE GAX",
            "LATIN CAPITAL LETTER A WITH MACRON AND GRAVE", // a named sequence
            "LINE FEED (LF)",
        ] {
            assert_eq!(lookup(name), None, "{name:?}");
        }
    }
}
