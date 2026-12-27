# MicroPython `tests/cpydiff` — a CHECKLIST of CPython-divergence classes (unscored)

`tests/cpydiff/` @ 09f5bb44 (MIT) is MicroPython's own catalogue of where MicroPython differs from CPython. Here each program is run through `tests/conformance/harness.py micropython/cpydiff --checklist` against CPython 3.14.7 (expectations regenerated; MicroPython's documented behaviour is never the oracle) as a checklist of divergence CLASSES for the paper: which classes PythScribe matches, refuses, or diverges on. It is **not a gate and not scored** (no baseline, no ratchet, not in the pip suite); the scored arm is `tests/conformance/micropython/`. 78 programs vendored (4 excluded at vendor time, see `MANIFEST.json`).

Status per program (JS path; WASM in brackets). `issue` = the root-class issue when the row's failure signature maps to one filed from the scored arms; blank = not yet mapped (triage happens only for scored arms).

Totals (JS): crash 28, diverge 17, match 26, refuse 7.

## `core_*` — crash 5, diverge 8, match 8, refuse 3

| Program | JS [WASM] | Issue | MicroPython's divergence (its own description) |
|---|---|---|---|
| core_class_delnotimpl | crash [crash] | #536 | Special method __del__ not implemented for user-defined classes |
| core_class_dir | diverge [diverge] |  | dir() does not convert __dir__ return value to a sorted list |
| core_class_initsubclass | diverge [diverge] |  | ``__init_subclass__`` isn't automatically called. |
| core_class_initsubclass_autoclassmethod | diverge [diverge] |  | ``__init_subclass__`` isn't an implicit classmethod. |
| core_class_initsubclass_kwargs | refuse [refuse] |  | MicroPython doesn't support parameterized ``__init_subclass__`` class customization. |
| core_class_initsubclass_super | crash [crash] | #539 | ``__init_subclass__`` can't be defined a cooperatively-recursive way. |
| core_class_mro | crash [crash] | #517 | Method Resolution Order (MRO) is not compliant with CPython |
| core_class_name_mangling | diverge [diverge] |  | Private Class Members name mangling is not implemented |
| core_class_strrettype | diverge [diverge] |  | ``__str__`` returning non-string type does not raise TypeError |
| core_class_subclassret | crash [crash] | #517 | str() does not preserve str subclass type from ``__str__`` or ``__repr__`` return value |
| core_class_super_init | crash [crash] | #517 | When inheriting native types, calling a method in ``__init__(self, ...)`` before ``super().__init__()`` raises an ``AttributeError`` (or segfaults if ``MICROPY_BUILTIN_METHOD_CHECK_SELF_ARG`` is not enabled). |
| core_class_supermultiple | match [offwasm] |  | When inheriting from multiple classes super() only calls one class |
| core_class_superproperty | match [offwasm] |  | Calling super() getter property in subclass will return a property object, not the value |
| core_exception_construction | match [offwasm] |  | Throwing a derived exception class instance in its `__init__` without first calling ``super().__init__`` is a TypeError |
| core_fstring_concat | match [offwasm] |  | f-strings don't support concatenation with adjacent literals if the adjacent literals contain braces |
| core_fstring_parser | match [offwasm] |  | f-strings cannot support expressions that require parsing to resolve unbalanced nested braces and brackets |
| core_fstring_repr | match [offwasm] |  | f-strings don't support !a conversions |
| core_function_argcount | diverge [diverge] |  | Error messages for methods may display unexpected argument counts |
| core_function_moduleattr | diverge [diverge] |  | Function objects do not have the ``__module__`` attribute |
| core_function_star | match [offwasm] |  | ``*args`` cannot follow a keyword argument |
| core_function_userattr | match [match] |  | User-defined attributes for functions are not supported |
| core_generator_noexit | diverge [diverge] |  | Context manager __exit__() not called in a generator which does not run to completion |
| core_locals | refuse [refuse] |  | Local variables aren't included in locals() result |
| core_locals_eval | refuse [refuse] |  | Code running in eval() function doesn't have access to local variables |

## `module_*` — crash 2

| Program | JS [WASM] | Issue | MicroPython's divergence (its own description) |
|---|---|---|---|
| module_array_comparison | crash [crash] | #536 | Comparison between different typecodes not supported |
| module_array_constructor | crash [crash] |  | Overflow checking is not implemented |

## `modules_*` — crash 10, diverge 1, match 1

| Program | JS [WASM] | Issue | MicroPython's divergence (its own description) |
|---|---|---|---|
| modules_array_containment | crash [crash] | #536 | Looking for integer not implemented |
| modules_array_deletion | crash [crash] | #536 | Array deletion not implemented |
| modules_array_subscrstep | crash [crash] | #536 | Subscript with step != 1 is not yet implemented |
| modules_errno_enotsup | crash [crash] | #536 | MicroPython does not include ``ENOTSUP`` as a name for errno 95. |
| modules_json_nonserializable | diverge [diverge] |  | JSON module does not throw exception when object is not serialisable |
| modules_os_environ | crash [crash] |  | ``environ`` attribute is not implemented |
| modules_os_getenv | crash [crash] | #539 | ``getenv`` returns actual value instead of cached value |
| modules_random_randint | match [diverge] |  | ``randint`` method can only return an integer that is at most the native word size. |
| modules_struct_fewargs | crash [crash] | #536 | Struct pack with too few args, not checked by MicroPython |
| modules_struct_manyargs | crash [crash] | #536 | Struct pack with too many args, not checked by MicroPython |
| modules_struct_whitespace_in_format | crash [crash] | #536 | Struct pack with whitespace in format, whitespace ignored by CPython, error on MicroPython |
| modules_sys_stdassign | crash [crash] |  | Overriding sys.stdin, sys.stdout and sys.stderr not possible |

## `syntax_*` — diverge 1, match 1, refuse 3

| Program | JS [WASM] | Issue | MicroPython's divergence (its own description) |
|---|---|---|---|
| syntax_annotation_expression | refuse [refuse] |  | MicroPython accepts type annotations on expressions where CPython forbids them. |
| syntax_arg_unpacking | match [offwasm] |  | Argument unpacking does not work if the argument being unpacked is the nth or greater argument where n is the number of bits in an MP_SMALL_INT. |
| syntax_literal_underscore | refuse [refuse] |  | MicroPython accepts underscores in numeric literals where CPython doesn't |
| syntax_spaces | refuse [refuse] |  | MicroPython requires spaces between literal numbers and keywords or ".", CPython doesn't |
| syntax_unicode_nameesc | diverge [diverge] |  | Unicode name escapes are not implemented |

## `types_*` — crash 11, diverge 7, match 16, refuse 1

| Program | JS [WASM] | Issue | MicroPython's divergence (its own description) |
|---|---|---|---|
| types_bytearray_sliceassign | match [offwasm] |  | Array slice assignment with unsupported RHS |
| types_bytes_decode_encoding | crash [crash] |  | bytes.decode() only supports encoding arguments 'utf8', 'utf-8' and 'ascii'. Other encodings like 'latin-1' are not supported. Other string forms such as 'UTF8' are not supported. |
| types_bytes_decode_kwargs | diverge [diverge] | #539 | bytes.decode() does not accept keyword arguments, only positional arguments |
| types_bytes_encoding | diverge [diverge] |  | bytes() constructor only supports encoding arguments 'utf8', 'utf-8' and 'ascii'. Other encodings like 'latin-1' are not supported. Other string forms such as 'UTF8' are not supported. |
| types_bytes_format | diverge [diverge] |  | bytes objects support .format() method |
| types_bytes_keywords | crash [crash] |  | bytes() with keywords not implemented |
| types_bytes_subscrstep | match [offwasm] |  | Bytes subscription with step != 1 not implemented |
| types_complex_parser | match [offwasm] |  | MicroPython's complex() accepts certain incorrect values that CPython rejects |
| types_dict_keys_set | crash [crash] |  | Dictionary keys view does not behave as a set. |
| types_exception_attrs | crash [crash] |  | All exceptions have readable ``value`` and ``errno`` attributes, not just ``StopIteration`` and ``OSError``. |
| types_exception_chaining | diverge [diverge] |  | Exception chaining not implemented |
| types_exception_instancevar | crash [crash] | #538 | User-defined attributes for builtin exceptions are not supported |
| types_exception_loops | match [offwasm] |  | Exception in while loop condition may have unexpected line number |
| types_exception_subclassinit | crash [crash] | #539 | Exception.__init__ method does not exist. |
| types_float_implicit_conversion | match [offwasm] |  | MicroPython allows implicit conversion of objects in maths operations while CPython does not. |
| types_int_bit_length | crash [crash] | #539 | ``bit_length`` method doesn't exist. |
| types_int_subclassconv | crash [crash] | #517 | No int conversion for int-derived types available |
| types_list_delete_subscrstep | match [offwasm] |  | List delete with step != 1 not implemented |
| types_list_store_noniter | match [offwasm] |  | List slice-store with non-iterable on RHS is not implemented |
| types_list_store_subscrstep | match [offwasm] |  | List store with step != 1 not implemented |
| types_memoryview_invalid | refuse [refuse] |  | memoryview can become invalid if its target is resized |
| types_oserror_errnomap | crash [crash] |  | OSError constructor returns a plain OSError for all errno values, rather than a relevant subtype. |
| types_range_limits | diverge [diverge] |  | Range arguments must fit in a machine word; large start or stop values misbehave. |
| types_str_encode_encoding | crash [crash] | #538 | str.encode() constructor only supports encoding arguments 'utf8', 'utf-8' and 'ascii'. Other encodings like 'latin-1' are not supported. Other string forms such as 'UTF8' are not supported. |
| types_str_encode_errors | match [offwasm] |  | str.encode() and bytes() constructor ignore any ``errors`` argument specified. If the encoding is specified as ``'ascii'`` and a non-ASCII byte is found in the string then an exception is always raised. |
| types_str_encoding | diverge [diverge] |  | str() constructor only supports encoding arguments 'utf8', 'utf-8' and 'ascii'. Other encodings like 'latin-1' are not supported. Other string forms such as 'UTF8' are not supported. |
| types_str_formatsep | match [offwasm] |  | MicroPython accepts the "," grouping option with any radix, unlike CPython |
| types_str_formatsep_float | match [offwasm] |  | MicroPython accepts but does not properly implement the "," or "_" grouping character for float values |
| types_str_formatsubscr | match [offwasm] |  | Attributes/subscr not implemented |
| types_str_keywords | diverge [diverge] |  | str(...) with keywords not implemented |
| types_str_ljust_rjust | match [offwasm] |  | str.ljust() and str.rjust() not implemented |
| types_str_repr_nonprintable | crash [crash] |  | repr() may print some non-printable Unicode characters literally instead of as escape sequences |
| types_str_rsplitnone | match [offwasm] |  | None as first argument for rsplit such as str.rsplit(None, n) not implemented |
| types_str_subscrstep | match [offwasm] |  | Subscript with step != 1 is not yet implemented |
| types_tuple_subscrstep | match [offwasm] |  | Tuple load with step != 1 not implemented |
