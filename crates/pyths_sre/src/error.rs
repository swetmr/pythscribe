//! Structured errors (requirements 4.2.1): the exception KIND, the message TEMPLATE (CPython's text with its `%r` /
//! `%s` / `%d` markers kept), the ARGUMENTS as spans into the pattern (never pre-formatted: the consumer formats `%r`
//! with its ONE repr authority) and the position with CPython's `lineno` / `colno`.
use crate::alloc::MemoryError;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ErrKind {
    /// `re.PatternError` (= `re.error`).
    PatternError,
    OverflowError,
    RecursionError,
    IndexError,
    ValueError,
    MemoryError,
    /// requirements 4.8: a refused construct (`\N{...}`), named by the template.
    NotImplementedError,
}

impl ErrKind {
    pub fn name(self) -> &'static str {
        match self {
            ErrKind::PatternError => "PatternError",
            ErrKind::OverflowError => "OverflowError",
            ErrKind::RecursionError => "RecursionError",
            ErrKind::IndexError => "IndexError",
            ErrKind::ValueError => "ValueError",
            ErrKind::MemoryError => "MemoryError",
            ErrKind::NotImplementedError => "NotImplementedError",
        }
    }
}

/// Every message of `_parser.py` / `_compiler.py` (3.14.7) that a `str` pattern can reach, plus the port's own.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u32)]
pub enum Template {
    BadEscapeEndOfPattern,
    BadEscape,
    IncompleteEscape,
    OctalEscapeOutOfRange,
    UnterminatedCharacterSet,
    BadCharacterRange,
    RepetitionNumberTooLarge,
    MinRepeatGreaterThanMax,
    NothingToRepeat,
    MultipleRepeat,
    UnexpectedEndOfPattern,
    UnknownExtensionP,
    UnknownExtensionLt,
    UnknownExtension,
    MissingParenUnterminatedComment,
    MissingParenUnterminatedSubpattern,
    MissingGroupName,
    MissingCharacterName,
    MissingGtUnterminatedName,
    MissingParenUnterminatedName,
    MissingRbraceUnterminatedName,
    BadCharacterInGroupName,
    UnknownGroupName,
    CannotReferToOpenGroup,
    CannotReferToLookbehindGroup,
    InvalidGroupReference,
    BadGroupNumber,
    ConditionalBackrefMoreThanTwoBranches,
    GlobalFlagsNotAtStart,
    TooManyGroups,
    RedefinitionOfGroupName,
    BadInlineFlagsLWithStr,
    BadInlineFlagsIncompatible,
    MissingDashColonOrParen,
    UnknownFlag,
    CannotTurnOnGlobalFlag,
    MissingFlag,
    CannotTurnOffTypeFlags,
    MissingColon,
    CannotTurnOffGlobalFlag,
    FlagTurnedOnAndOff,
    UnbalancedParenthesis,
    LocaleWithStrPattern,
    AsciiAndUnicodeIncompatible,
    LooksTooMuchBehind,
    LookBehindFixedWidth,
    MissingLt,
    MaximumRecursionDepth,
    MemoryExhausted,
    RefusedNamedEscape,
    // requirements 4.3: an engine invariant failure is `refused {construct: "internal: <what>"}`, never a value
    InternalIllegalOpcode,
    InternalIllegalState,
    InternalNoProgress,
    InternalWrongSpan,
    InternalCasefix,
    InternalBadInput,
    NoSuchGroup,
}

impl Template {
    /// CPython's message text, `%` markers kept (`%r` repr of a span, `%s` the span's text, `%d` a decimal).
    pub fn text(self) -> &'static str {
        use Template::*;
        match self {
            BadEscapeEndOfPattern => "bad escape (end of pattern)",
            BadEscape => "bad escape %s",
            IncompleteEscape => "incomplete escape %s",
            OctalEscapeOutOfRange => "octal escape value %s outside of range 0-0o377",
            UnterminatedCharacterSet => "unterminated character set",
            BadCharacterRange => "bad character range %s-%s",
            RepetitionNumberTooLarge => "the repetition number is too large",
            MinRepeatGreaterThanMax => "min repeat greater than max repeat",
            NothingToRepeat => "nothing to repeat",
            MultipleRepeat => "multiple repeat",
            UnexpectedEndOfPattern => "unexpected end of pattern",
            UnknownExtensionP => "unknown extension ?P%s",
            UnknownExtensionLt => "unknown extension ?<%s",
            UnknownExtension => "unknown extension ?%s",
            MissingParenUnterminatedComment => "missing ), unterminated comment",
            MissingParenUnterminatedSubpattern => "missing ), unterminated subpattern",
            MissingGroupName => "missing group name",
            MissingCharacterName => "missing character name",
            MissingGtUnterminatedName => "missing >, unterminated name",
            MissingParenUnterminatedName => "missing ), unterminated name",
            MissingRbraceUnterminatedName => "missing }, unterminated name",
            BadCharacterInGroupName => "bad character in group name %r",
            UnknownGroupName => "unknown group name %r",
            CannotReferToOpenGroup => "cannot refer to an open group",
            CannotReferToLookbehindGroup => {
                "cannot refer to group defined in the same lookbehind subpattern"
            }
            InvalidGroupReference => "invalid group reference %d",
            BadGroupNumber => "bad group number",
            ConditionalBackrefMoreThanTwoBranches => {
                "conditional backref with more than two branches"
            }
            GlobalFlagsNotAtStart => "global flags not at the start of the expression",
            TooManyGroups => "too many groups",
            RedefinitionOfGroupName => "redefinition of group name %r as group %d; was group %d",
            BadInlineFlagsLWithStr => "bad inline flags: cannot use 'L' flag with a str pattern",
            BadInlineFlagsIncompatible => {
                "bad inline flags: flags 'a', 'u' and 'L' are incompatible"
            }
            MissingDashColonOrParen => "missing -, : or )",
            UnknownFlag => "unknown flag",
            CannotTurnOnGlobalFlag => "bad inline flags: cannot turn on global flag",
            MissingFlag => "missing flag",
            CannotTurnOffTypeFlags => "bad inline flags: cannot turn off flags 'a', 'u' and 'L'",
            MissingColon => "missing :",
            CannotTurnOffGlobalFlag => "bad inline flags: cannot turn off global flag",
            FlagTurnedOnAndOff => "bad inline flags: flag turned on and off",
            UnbalancedParenthesis => "unbalanced parenthesis",
            LocaleWithStrPattern => "cannot use LOCALE flag with a str pattern",
            AsciiAndUnicodeIncompatible => "ASCII and UNICODE flags are incompatible",
            LooksTooMuchBehind => "looks too much behind",
            LookBehindFixedWidth => "look-behind requires fixed-width pattern",
            MissingLt => "missing <",
            MaximumRecursionDepth => "maximum recursion depth exceeded",
            MemoryExhausted => "regex engine out of memory",
            RefusedNamedEscape => {
                "regex construct \\N{...} (named Unicode escape) is not supported by PythScribe; it runs on CPython"
            }
            InternalIllegalOpcode => "internal: illegal opcode",
            InternalIllegalState => "internal: illegal state",
            InternalNoProgress => "internal: scan did not advance",
            InternalWrongSpan => "internal: the span of a capturing group is wrong",
            InternalCasefix => "internal: a casefix set does not fit the adapter",
            InternalBadInput => "internal: a malformed engine input record",
            NoSuchGroup => "no such group",
        }
    }

    /// A stable id for the `OutRec` error record.
    pub fn id(self) -> u32 {
        self as u32
    }

    /// The number of templates (ids are `0..COUNT`).
    pub const COUNT: u32 = Template::NoSuchGroup as u32 + 1;

    /// The template of an id (the harness's decoder table).
    #[cfg(feature = "native")]
    pub fn from_id(id: u32) -> Option<Template> {
        if id < Self::COUNT {
            // SAFETY: `Template` is `repr(u32)` with the contiguous discriminants `0..COUNT`.
            Some(unsafe { core::mem::transmute::<u32, Template>(id) })
        } else {
            None
        }
    }
}

/// A message argument: a span of the PATTERN's code points, a decimal number kept as its digit span (never
/// truncated), or a small integer.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Arg {
    /// `pattern[start..end]`, formatted by `%r` (repr) or `%s` (text).
    Span(u32, u32),
    /// `int(pattern[start..end])` printed by `%d` (full digits, leading zeros dropped).
    Decimal(u32, u32),
    /// A small integer (`%d`).
    Int(u64),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SreError {
    pub kind: ErrKind,
    pub template: Template,
    pub args: [Arg; 3],
    pub nargs: u8,
    /// `PatternError.pos` (None for the kinds CPython raises without a position).
    pub pos: Option<i64>,
    pub lineno: Option<i64>,
    pub colno: Option<i64>,
}

impl SreError {
    pub fn new(kind: ErrKind, template: Template) -> Self {
        SreError {
            kind,
            template,
            args: [Arg::Int(0); 3],
            nargs: 0,
            pos: None,
            lineno: None,
            colno: None,
        }
    }

    pub fn arg(mut self, a: Arg) -> Self {
        if (self.nargs as usize) < 3 {
            self.args[self.nargs as usize] = a;
            self.nargs += 1;
        }
        self
    }

    pub fn args(&self) -> &[Arg] {
        &self.args[..self.nargs as usize]
    }

    /// `PatternError.__init__`: the position plus CPython's lineno / colno over the pattern.
    pub fn at(mut self, pattern: &[u32], pos: i64) -> Self {
        self.pos = Some(pos);
        let upto = pos.clamp(0, pattern.len() as i64) as usize;
        let mut lineno = 1i64;
        let mut last_nl: i64 = -1;
        for (i, &c) in pattern[..upto].iter().enumerate() {
            if c == 0x0A {
                lineno += 1;
                last_nl = i as i64;
            }
        }
        self.lineno = Some(lineno);
        self.colno = Some(pos - last_nl);
        self
    }
}

impl From<MemoryError> for SreError {
    fn from(_: MemoryError) -> Self {
        SreError::new(ErrKind::MemoryError, Template::MemoryExhausted)
    }
}
