# Type stubs for `fractions` — exact rational arithmetic
# (runtime/src/stdlib/fractions.js, a port of CPython 3.14's Lib/fractions.py).
#
# The whole public surface of CPython's `fractions.Fraction`: construction from an int, a Fraction, a str, a
# float, a Decimal or anything with `as_integer_ratio()` (or a numerator / denominator pair of Rationals);
# from_float / from_number / from_decimal; limit_denominator; is_integer / as_integer_ratio; the arithmetic and
# comparison operators (mixing with float / complex gives a float / complex, as in CPython); round / floor /
# ceil / trunc; hash (equal to the hash of an equal int / float); format() with every spec CPython accepts.

from typing import Any, Optional, Tuple, Union


class Fraction:
    numerator: int
    denominator: int
    real: "Fraction"
    imag: int

    def __init__(self, numerator: Any = 0, denominator: Optional[Any] = None) -> None:
        ...

    @classmethod
    def from_number(cls, number: Any) -> "Fraction":
        ...

    @classmethod
    def from_float(cls, f: Any) -> "Fraction":
        ...

    @classmethod
    def from_decimal(cls, dec: Any) -> "Fraction":
        ...

    def is_integer(self) -> bool:
        ...

    def as_integer_ratio(self) -> Tuple[int, int]:
        ...

    def limit_denominator(self, max_denominator: int = 1000000) -> "Fraction":
        ...

    def conjugate(self) -> "Fraction":
        ...

    def __add__(self, other: Any) -> Any:
        ...

    def __radd__(self, other: Any) -> Any:
        ...

    def __sub__(self, other: Any) -> Any:
        ...

    def __rsub__(self, other: Any) -> Any:
        ...

    def __mul__(self, other: Any) -> Any:
        ...

    def __rmul__(self, other: Any) -> Any:
        ...

    def __truediv__(self, other: Any) -> Any:
        ...

    def __rtruediv__(self, other: Any) -> Any:
        ...

    def __floordiv__(self, other: Any) -> Any:
        ...

    def __rfloordiv__(self, other: Any) -> Any:
        ...

    def __mod__(self, other: Any) -> Any:
        ...

    def __rmod__(self, other: Any) -> Any:
        ...

    def __divmod__(self, other: Any) -> Any:
        ...

    def __rdivmod__(self, other: Any) -> Any:
        ...

    def __pow__(self, other: Any, modulo: Any = None) -> Any:
        ...

    def __rpow__(self, other: Any, modulo: Any = None) -> Any:
        ...

    def __neg__(self) -> "Fraction":
        ...

    def __abs__(self) -> "Fraction":
        ...

    def __pos__(self) -> "Fraction":
        ...

    def __int__(self) -> int:
        ...

    def __float__(self) -> float:
        ...

    def __complex__(self) -> complex:
        ...

    def __trunc__(self) -> int:
        ...

    def __floor__(self) -> int:
        ...

    def __ceil__(self) -> int:
        ...

    def __round__(self, ndigits: Any = None) -> Any:
        ...

    def __bool__(self) -> bool:
        ...

    def __hash__(self) -> int:
        ...

    def __eq__(self, other: Any) -> Any:
        ...

    def __lt__(self, other: Any) -> Any:
        ...

    def __le__(self, other: Any) -> Any:
        ...

    def __gt__(self, other: Any) -> Any:
        ...

    def __ge__(self, other: Any) -> Any:
        ...

    def __format__(self, format_spec: str) -> str:
        ...

    def __copy__(self) -> "Fraction":
        ...

    def __deepcopy__(self, memo: Any) -> "Fraction":
        ...

    def __str__(self) -> str:
        ...

    def __repr__(self) -> str:
        ...
