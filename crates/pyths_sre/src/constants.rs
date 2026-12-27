//! Port of `Lib/re/_constants.py` (3.14.7, `MAGIC 20230612`): the opcode / position / category numbers and their names
//! (for `dump()` and `dis()`), the flags, the limits.
#![allow(dead_code)]

pub const MAGIC: u32 = 20230612;
/// `_sre.MAXREPEAT` (4294967295).
pub const MAXREPEAT: u32 = u32::MAX;
/// `_sre.MAXGROUPS` (1073741823).
pub const MAXGROUPS: u64 = 1_073_741_823;
/// `_sre.CODESIZE * 8`.
pub const CODEBITS: u32 = 32;
/// `(1 << _CODEBITS) - 1`.
pub const MAXCODE: u64 = (1u64 << 32) - 1;
/// `_parser.MAXWIDTH = 1 << 64` (larger than MAXREPEAT, MAXCODE and sys.maxsize).
pub const MAXWIDTH: u128 = 1u128 << 64;
/// requirements 4.2.1 / 4.2.5: the one depth bound of the parser, compiler, `dump` and `dis` recursion.
pub const SRE_MAX_DEPTH: u32 = 300;

macro_rules! codes {
    ($names:ident; $($name:ident = $v:expr),* $(,)?) => {
        $(pub const $name: u32 = $v;)*
        pub const $names: &[&str] = &[$(stringify!($name)),*];
    };
}

// operators (OPCODES; MIN_REPEAT / MAX_REPEAT occur in the parser output only)
codes!(OPCODE_NAMES;
    FAILURE = 0, SUCCESS = 1,
    ANY = 2, ANY_ALL = 3,
    ASSERT = 4, ASSERT_NOT = 5,
    AT = 6,
    BRANCH = 7,
    CATEGORY = 8,
    CHARSET = 9, BIGCHARSET = 10,
    GROUPREF = 11, GROUPREF_EXISTS = 12,
    IN = 13,
    INFO = 14,
    JUMP = 15,
    LITERAL = 16,
    MARK = 17,
    MAX_UNTIL = 18,
    MIN_UNTIL = 19,
    NOT_LITERAL = 20,
    NEGATE = 21,
    RANGE = 22,
    REPEAT = 23,
    REPEAT_ONE = 24,
    SUBPATTERN = 25,
    MIN_REPEAT_ONE = 26,
    ATOMIC_GROUP = 27,
    POSSESSIVE_REPEAT = 28,
    POSSESSIVE_REPEAT_ONE = 29,
    GROUPREF_IGNORE = 30,
    IN_IGNORE = 31,
    LITERAL_IGNORE = 32,
    NOT_LITERAL_IGNORE = 33,
    GROUPREF_LOC_IGNORE = 34,
    IN_LOC_IGNORE = 35,
    LITERAL_LOC_IGNORE = 36,
    NOT_LITERAL_LOC_IGNORE = 37,
    GROUPREF_UNI_IGNORE = 38,
    IN_UNI_IGNORE = 39,
    LITERAL_UNI_IGNORE = 40,
    NOT_LITERAL_UNI_IGNORE = 41,
    RANGE_UNI_IGNORE = 42,
    MIN_REPEAT = 43, MAX_REPEAT = 44,
);

// positions (ATCODES)
codes!(AT_NAMES;
    AT_BEGINNING = 0, AT_BEGINNING_LINE = 1, AT_BEGINNING_STRING = 2,
    AT_BOUNDARY = 3, AT_NON_BOUNDARY = 4,
    AT_END = 5, AT_END_LINE = 6, AT_END_STRING = 7,
    AT_LOC_BOUNDARY = 8, AT_LOC_NON_BOUNDARY = 9,
    AT_UNI_BOUNDARY = 10, AT_UNI_NON_BOUNDARY = 11,
);

// categories (CHCODES)
codes!(CH_NAMES;
    CATEGORY_DIGIT = 0, CATEGORY_NOT_DIGIT = 1,
    CATEGORY_SPACE = 2, CATEGORY_NOT_SPACE = 3,
    CATEGORY_WORD = 4, CATEGORY_NOT_WORD = 5,
    CATEGORY_LINEBREAK = 6, CATEGORY_NOT_LINEBREAK = 7,
    CATEGORY_LOC_WORD = 8, CATEGORY_LOC_NOT_WORD = 9,
    CATEGORY_UNI_DIGIT = 10, CATEGORY_UNI_NOT_DIGIT = 11,
    CATEGORY_UNI_SPACE = 12, CATEGORY_UNI_NOT_SPACE = 13,
    CATEGORY_UNI_WORD = 14, CATEGORY_UNI_NOT_WORD = 15,
    CATEGORY_UNI_LINEBREAK = 16, CATEGORY_UNI_NOT_LINEBREAK = 17,
);

/// `OP_IGNORE` / `OP_LOCALE_IGNORE` / `OP_UNICODE_IGNORE` for LITERAL / NOT_LITERAL.
pub fn op_ignore(op: u32) -> u32 {
    if op == LITERAL {
        LITERAL_IGNORE
    } else {
        NOT_LITERAL_IGNORE
    }
}
pub fn op_locale_ignore(op: u32) -> u32 {
    if op == LITERAL {
        LITERAL_LOC_IGNORE
    } else {
        NOT_LITERAL_LOC_IGNORE
    }
}
pub fn op_unicode_ignore(op: u32) -> u32 {
    if op == LITERAL {
        LITERAL_UNI_IGNORE
    } else {
        NOT_LITERAL_UNI_IGNORE
    }
}

/// `AT_MULTILINE`.
pub fn at_multiline(at: u32) -> u32 {
    match at {
        AT_BEGINNING => AT_BEGINNING_LINE,
        AT_END => AT_END_LINE,
        x => x,
    }
}
/// `AT_LOCALE`.
pub fn at_locale(at: u32) -> u32 {
    match at {
        AT_BOUNDARY => AT_LOC_BOUNDARY,
        AT_NON_BOUNDARY => AT_LOC_NON_BOUNDARY,
        x => x,
    }
}
/// `AT_UNICODE`.
pub fn at_unicode(at: u32) -> u32 {
    match at {
        AT_BOUNDARY => AT_UNI_BOUNDARY,
        AT_NON_BOUNDARY => AT_UNI_NON_BOUNDARY,
        x => x,
    }
}
/// `CH_LOCALE`.
pub fn ch_locale(ch: u32) -> u32 {
    match ch {
        CATEGORY_WORD => CATEGORY_LOC_WORD,
        CATEGORY_NOT_WORD => CATEGORY_LOC_NOT_WORD,
        x => x,
    }
}
/// `CH_UNICODE`.
pub fn ch_unicode(ch: u32) -> u32 {
    match ch {
        CATEGORY_DIGIT => CATEGORY_UNI_DIGIT,
        CATEGORY_NOT_DIGIT => CATEGORY_UNI_NOT_DIGIT,
        CATEGORY_SPACE => CATEGORY_UNI_SPACE,
        CATEGORY_NOT_SPACE => CATEGORY_UNI_NOT_SPACE,
        CATEGORY_WORD => CATEGORY_UNI_WORD,
        CATEGORY_NOT_WORD => CATEGORY_UNI_NOT_WORD,
        CATEGORY_LINEBREAK => CATEGORY_UNI_LINEBREAK,
        CATEGORY_NOT_LINEBREAK => CATEGORY_UNI_NOT_LINEBREAK,
        x => x,
    }
}
/// `CH_NEGATE` (the even/odd pairing of CHCODES).
pub fn ch_negate(ch: u32) -> u32 {
    ch ^ 1
}

// flags
pub const SRE_FLAG_IGNORECASE: u32 = 2;
pub const SRE_FLAG_LOCALE: u32 = 4;
pub const SRE_FLAG_MULTILINE: u32 = 8;
pub const SRE_FLAG_DOTALL: u32 = 16;
pub const SRE_FLAG_UNICODE: u32 = 32;
pub const SRE_FLAG_VERBOSE: u32 = 64;
pub const SRE_FLAG_DEBUG: u32 = 128;
pub const SRE_FLAG_ASCII: u32 = 256;

// flags for the INFO primitive
pub const SRE_INFO_PREFIX: u32 = 1;
pub const SRE_INFO_LITERAL: u32 = 2;
pub const SRE_INFO_CHARSET: u32 = 4;

/// `_parser.TYPE_FLAGS`, `GLOBAL_FLAGS`.
pub const TYPE_FLAGS: u32 = SRE_FLAG_ASCII | SRE_FLAG_LOCALE | SRE_FLAG_UNICODE;
pub const GLOBAL_FLAGS: u32 = SRE_FLAG_DEBUG;

/// `_parser.FLAGS`: the inline flag letters.
pub fn inline_flag(c: u32) -> Option<u32> {
    Some(match c {
        0x69 => SRE_FLAG_IGNORECASE, // i
        0x4C => SRE_FLAG_LOCALE,     // L
        0x6D => SRE_FLAG_MULTILINE,  // m
        0x73 => SRE_FLAG_DOTALL,     // s
        0x78 => SRE_FLAG_VERBOSE,    // x
        0x61 => SRE_FLAG_ASCII,      // a
        0x75 => SRE_FLAG_UNICODE,    // u
        _ => return None,
    })
}

pub fn opcode_name(op: u32) -> &'static str {
    OPCODE_NAMES.get(op as usize).copied().unwrap_or("?")
}
pub fn at_name(at: u32) -> &'static str {
    AT_NAMES.get(at as usize).copied().unwrap_or("?")
}
pub fn ch_name(ch: u32) -> &'static str {
    CH_NAMES.get(ch as usize).copied().unwrap_or("?")
}
