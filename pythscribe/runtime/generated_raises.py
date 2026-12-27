"""GENERATED FILE -- do not edit by hand. Source: verification/message-table.json `generated_raises`;
generator: scripts/gen_generated_raises.py.

#565: code -> (CPython class name, CPython args) of every raise the WASM compiler GENERATES. `args` is None
where CPython's message is value-dependent: the class is raised with the kernel's pooled message, if any.
"""
from __future__ import annotations

GENERATED_RAISES: dict[int, tuple[str, tuple | None]] = {
    32: ('ZeroDivisionError', ('division by zero',)),  # int_divmod_zero
    33: ('ZeroDivisionError', ('division by zero',)),  # int_true_div_zero
    34: ('ZeroDivisionError', ('division by zero',)),  # float_div_zero
    35: ('IndexError', ('list index out of range',)),  # list_index
    36: ('IndexError', ('list assignment index out of range',)),  # list_assign_index
    37: ('ValueError', ('cannot convert float NaN to integer',)),  # float_nan_to_int
    38: ('OverflowError', ('cannot convert float infinity to integer',)),  # float_inf_to_int
    39: ('ValueError', ('negative shift count',)),  # negative_shift
    40: ('ZeroDivisionError', ('zero to a negative power',)),  # zero_neg_pow
    41: ('ValueError', ('math domain error',)),  # math_domain
    42: ('OverflowError', ('math range error',)),  # math_range
    43: ('OverflowError', (34, 'Numerical result out of range')),  # float_pow_overflow
    44: ('OverflowError', ('complex exponentiation',)),  # complex_pow_overflow
    45: ('ValueError', ('range() arg 3 must not be zero',)),  # range_step_zero
    46: ('TypeError', ("'float' object cannot be interpreted as an integer",)),  # range_float_arg
    47: ('ValueError', ('Integers to negative integer powers are not allowed.',)),  # np_neg_int_pow
    48: ('IndexError', ('string index out of range',)),  # str_index
    49: ('ValueError', ('substring not found',)),  # substring_not_found
    50: ('ValueError', ('empty separator',)),  # empty_separator
    51: ('ValueError', ('slice step cannot be zero',)),  # slice_step_zero
    52: ('TypeError', ('The fill character must be exactly one character long',)),  # fill_char
    53: ('TypeError', ("object of type 'NoneType' has no len()",)),  # len_none
    60: ('ValueError', None),  # math_value_domain
    61: ('OverflowError', None),  # np_int_range
    62: ('OverflowError', None),  # np_float_store_range
    63: ('IndexError', None),  # array_index
    64: ('TypeError', None),  # ord_length
    65: ('ValueError', None),  # engine_int_parse
    66: ('TypeError', None),  # engine_missing_type
    67: ('AttributeError', None),  # engine_missing_attr
}
