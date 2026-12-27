// GENERATED FILE -- do not edit by hand. Source: verification/message-table.json `generated_raises`,
// generator: scripts/gen_generated_raises.py (`--check` is the drift gate, `--lanes` the lane gate).
//! #565: the generated-raise table. A raise the WASM compiler GENERATES sets its entry's own `__err_code`
//! (32..99); a user `raise X` keeps X's class code (`exception_code`). Every lane decodes a code through a
//! copy generated from the same table, so the message CPython gives travels with the code.

/// One generated-raise site kind (one CPython deciding function).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum GenRaise {
    /// `ZeroDivisionError` `division by zero`
    IntDivmodZero,
    /// `ZeroDivisionError` `division by zero`
    IntTrueDivZero,
    /// `ZeroDivisionError` `division by zero`
    FloatDivZero,
    /// `IndexError` `list index out of range`
    ListIndex,
    /// `IndexError` `list assignment index out of range`
    ListAssignIndex,
    /// `ValueError` `cannot convert float NaN to integer`
    FloatNanToInt,
    /// `OverflowError` `cannot convert float infinity to integer`
    FloatInfToInt,
    /// `ValueError` `negative shift count`
    NegativeShift,
    /// `ZeroDivisionError` `zero to a negative power`
    ZeroNegPow,
    /// `ValueError` `math domain error`
    MathDomain,
    /// `OverflowError` `math range error`
    MathRange,
    /// `OverflowError` `(34, 'Numerical result out of range')`
    FloatPowOverflow,
    /// `OverflowError` `complex exponentiation`
    ComplexPowOverflow,
    /// `ValueError` `range() arg 3 must not be zero`
    RangeStepZero,
    /// `TypeError` `'float' object cannot be interpreted as an integer`
    RangeFloatArg,
    /// `ValueError` `Integers to negative integer powers are not allowed.`
    NpNegIntPow,
    /// `IndexError` `string index out of range`
    StrIndex,
    /// `ValueError` `substring not found`
    SubstringNotFound,
    /// `ValueError` `empty separator`
    EmptySeparator,
    /// `ValueError` `slice step cannot be zero`
    SliceStepZero,
    /// `TypeError` `The fill character must be exactly one character long`
    FillChar,
    /// `TypeError` `object of type 'NoneType' has no len()`
    LenNone,
    /// `ValueError` (value-dependent message)
    MathValueDomain,
    /// `OverflowError` (value-dependent message)
    NpIntRange,
    /// `OverflowError` (value-dependent message)
    NpFloatStoreRange,
    /// `IndexError` (value-dependent message)
    ArrayIndex,
    /// `TypeError` (value-dependent message)
    OrdLength,
    /// `ValueError` (value-dependent message)
    EngineIntParse,
    /// `TypeError` (value-dependent message)
    EngineMissingType,
    /// `AttributeError` (value-dependent message)
    EngineMissingAttr,
}

impl GenRaise {
    /// Every entry, in table order.
    pub const ALL: &'static [GenRaise] = &[
        GenRaise::IntDivmodZero,
        GenRaise::IntTrueDivZero,
        GenRaise::FloatDivZero,
        GenRaise::ListIndex,
        GenRaise::ListAssignIndex,
        GenRaise::FloatNanToInt,
        GenRaise::FloatInfToInt,
        GenRaise::NegativeShift,
        GenRaise::ZeroNegPow,
        GenRaise::MathDomain,
        GenRaise::MathRange,
        GenRaise::FloatPowOverflow,
        GenRaise::ComplexPowOverflow,
        GenRaise::RangeStepZero,
        GenRaise::RangeFloatArg,
        GenRaise::NpNegIntPow,
        GenRaise::StrIndex,
        GenRaise::SubstringNotFound,
        GenRaise::EmptySeparator,
        GenRaise::SliceStepZero,
        GenRaise::FillChar,
        GenRaise::LenNone,
        GenRaise::MathValueDomain,
        GenRaise::NpIntRange,
        GenRaise::NpFloatStoreRange,
        GenRaise::ArrayIndex,
        GenRaise::OrdLength,
        GenRaise::EngineIntParse,
        GenRaise::EngineMissingType,
        GenRaise::EngineMissingAttr,
    ];

    pub const fn code(self) -> i32 {
        match self {
            GenRaise::IntDivmodZero => 32,
            GenRaise::IntTrueDivZero => 33,
            GenRaise::FloatDivZero => 34,
            GenRaise::ListIndex => 35,
            GenRaise::ListAssignIndex => 36,
            GenRaise::FloatNanToInt => 37,
            GenRaise::FloatInfToInt => 38,
            GenRaise::NegativeShift => 39,
            GenRaise::ZeroNegPow => 40,
            GenRaise::MathDomain => 41,
            GenRaise::MathRange => 42,
            GenRaise::FloatPowOverflow => 43,
            GenRaise::ComplexPowOverflow => 44,
            GenRaise::RangeStepZero => 45,
            GenRaise::RangeFloatArg => 46,
            GenRaise::NpNegIntPow => 47,
            GenRaise::StrIndex => 48,
            GenRaise::SubstringNotFound => 49,
            GenRaise::EmptySeparator => 50,
            GenRaise::SliceStepZero => 51,
            GenRaise::FillChar => 52,
            GenRaise::LenNone => 53,
            GenRaise::MathValueDomain => 60,
            GenRaise::NpIntRange => 61,
            GenRaise::NpFloatStoreRange => 62,
            GenRaise::ArrayIndex => 63,
            GenRaise::OrdLength => 64,
            GenRaise::EngineIntParse => 65,
            GenRaise::EngineMissingType => 66,
            GenRaise::EngineMissingAttr => 67,
        }
    }

    pub const fn class(self) -> &'static str {
        match self {
            GenRaise::IntDivmodZero => "ZeroDivisionError",
            GenRaise::IntTrueDivZero => "ZeroDivisionError",
            GenRaise::FloatDivZero => "ZeroDivisionError",
            GenRaise::ListIndex => "IndexError",
            GenRaise::ListAssignIndex => "IndexError",
            GenRaise::FloatNanToInt => "ValueError",
            GenRaise::FloatInfToInt => "OverflowError",
            GenRaise::NegativeShift => "ValueError",
            GenRaise::ZeroNegPow => "ZeroDivisionError",
            GenRaise::MathDomain => "ValueError",
            GenRaise::MathRange => "OverflowError",
            GenRaise::FloatPowOverflow => "OverflowError",
            GenRaise::ComplexPowOverflow => "OverflowError",
            GenRaise::RangeStepZero => "ValueError",
            GenRaise::RangeFloatArg => "TypeError",
            GenRaise::NpNegIntPow => "ValueError",
            GenRaise::StrIndex => "IndexError",
            GenRaise::SubstringNotFound => "ValueError",
            GenRaise::EmptySeparator => "ValueError",
            GenRaise::SliceStepZero => "ValueError",
            GenRaise::FillChar => "TypeError",
            GenRaise::LenNone => "TypeError",
            GenRaise::MathValueDomain => "ValueError",
            GenRaise::NpIntRange => "OverflowError",
            GenRaise::NpFloatStoreRange => "OverflowError",
            GenRaise::ArrayIndex => "IndexError",
            GenRaise::OrdLength => "TypeError",
            GenRaise::EngineIntParse => "ValueError",
            GenRaise::EngineMissingType => "TypeError",
            GenRaise::EngineMissingAttr => "AttributeError",
        }
    }

    pub const fn id(self) -> &'static str {
        match self {
            GenRaise::IntDivmodZero => "int_divmod_zero",
            GenRaise::IntTrueDivZero => "int_true_div_zero",
            GenRaise::FloatDivZero => "float_div_zero",
            GenRaise::ListIndex => "list_index",
            GenRaise::ListAssignIndex => "list_assign_index",
            GenRaise::FloatNanToInt => "float_nan_to_int",
            GenRaise::FloatInfToInt => "float_inf_to_int",
            GenRaise::NegativeShift => "negative_shift",
            GenRaise::ZeroNegPow => "zero_neg_pow",
            GenRaise::MathDomain => "math_domain",
            GenRaise::MathRange => "math_range",
            GenRaise::FloatPowOverflow => "float_pow_overflow",
            GenRaise::ComplexPowOverflow => "complex_pow_overflow",
            GenRaise::RangeStepZero => "range_step_zero",
            GenRaise::RangeFloatArg => "range_float_arg",
            GenRaise::NpNegIntPow => "np_neg_int_pow",
            GenRaise::StrIndex => "str_index",
            GenRaise::SubstringNotFound => "substring_not_found",
            GenRaise::EmptySeparator => "empty_separator",
            GenRaise::SliceStepZero => "slice_step_zero",
            GenRaise::FillChar => "fill_char",
            GenRaise::LenNone => "len_none",
            GenRaise::MathValueDomain => "math_value_domain",
            GenRaise::NpIntRange => "np_int_range",
            GenRaise::NpFloatStoreRange => "np_float_store_range",
            GenRaise::ArrayIndex => "array_index",
            GenRaise::OrdLength => "ord_length",
            GenRaise::EngineIntParse => "engine_int_parse",
            GenRaise::EngineMissingType => "engine_missing_type",
            GenRaise::EngineMissingAttr => "engine_missing_attr",
        }
    }

    /// CPython's `str(e)` for this site (`None`: the message is value-dependent).
    pub const fn message(self) -> Option<&'static str> {
        match self {
            GenRaise::IntDivmodZero => Some("division by zero"),
            GenRaise::IntTrueDivZero => Some("division by zero"),
            GenRaise::FloatDivZero => Some("division by zero"),
            GenRaise::ListIndex => Some("list index out of range"),
            GenRaise::ListAssignIndex => Some("list assignment index out of range"),
            GenRaise::FloatNanToInt => Some("cannot convert float NaN to integer"),
            GenRaise::FloatInfToInt => Some("cannot convert float infinity to integer"),
            GenRaise::NegativeShift => Some("negative shift count"),
            GenRaise::ZeroNegPow => Some("zero to a negative power"),
            GenRaise::MathDomain => Some("math domain error"),
            GenRaise::MathRange => Some("math range error"),
            GenRaise::FloatPowOverflow => Some("(34, 'Numerical result out of range')"),
            GenRaise::ComplexPowOverflow => Some("complex exponentiation"),
            GenRaise::RangeStepZero => Some("range() arg 3 must not be zero"),
            GenRaise::RangeFloatArg => Some("'float' object cannot be interpreted as an integer"),
            GenRaise::NpNegIntPow => Some("Integers to negative integer powers are not allowed."),
            GenRaise::StrIndex => Some("string index out of range"),
            GenRaise::SubstringNotFound => Some("substring not found"),
            GenRaise::EmptySeparator => Some("empty separator"),
            GenRaise::SliceStepZero => Some("slice step cannot be zero"),
            GenRaise::FillChar => Some("The fill character must be exactly one character long"),
            GenRaise::LenNone => Some("object of type 'NoneType' has no len()"),
            GenRaise::MathValueDomain => None,
            GenRaise::NpIntRange => None,
            GenRaise::NpFloatStoreRange => None,
            GenRaise::ArrayIndex => None,
            GenRaise::OrdLength => None,
            GenRaise::EngineIntParse => None,
            GenRaise::EngineMissingType => None,
            GenRaise::EngineMissingAttr => None,
        }
    }

    /// The entry a generated code stands for.
    pub fn of_code(code: i32) -> Option<GenRaise> {
        GenRaise::ALL.iter().copied().find(|g| g.code() == code)
    }
}
