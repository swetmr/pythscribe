"""Spine M3 test kernels: plain module-level defs (the engine reads and BINDS their source, R-A1-9), shared by the
in-process tests and the no-pyarrow / node-scrubbed subprocess legs. Nothing here imports the engine."""
import math


def kind(x: float | None) -> int:
    """V-A2-5's observation probe (verbatim): 2 = None, 1 = NaN, 0 = a value."""
    return 2 if x is None else (1 if math.isnan(x) else 0)


def kind_ne(x: float | None) -> int:
    """The same probe through `x != x` (the NaN self-compare)."""
    return 2 if x is None else (1 if x != x else 0)


def sq(x: int) -> int:
    return x * x


def h(x: float) -> int:
    """D-11 / V-A2-6: an int column into `x: float` runs with `x` an int (`x // 2` is an int)."""
    return x // 2


def m(x: int) -> int:
    """V-A2-5b SPOT 5b: truthiness first (NaN is truthy)."""
    if not x:
        return -2
    return 1


def dbl(x: float) -> float:
    return x * 2.0


def g(x: int) -> int | None:
    """V-A2-10: an Optional return."""
    return None if x < 0 else x


def gb(x: int) -> bool | None:
    return None if x < 0 else x > 2


def pos(x: float) -> bool:
    return x > 1.0


def div(x: int, k: int) -> float:
    return x / k


def scale(x: float | None) -> float | None:
    return None if x is None else x * 1.5


def trunc(x: float) -> int:
    return int(x) if x == x else -1


def bcode(x: bool | None) -> int:
    return -1 if x is None else (1 if x else 0)


def ident(x: int) -> int:
    return x


def boolid(x: bool) -> bool:
    return x


def b2i(x: int) -> int:
    return x > 0


def i2f(x: int) -> float:
    return x


def i2b(x: int) -> bool:
    return x


def hypotf(x: float) -> float:
    return math.hypot(x, 1.0)  # no table row: CPython's algorithm needs a routine an engine kernel does not carry


def dictk(x: int) -> int:
    d = {"a": x}
    return d["a"]


def minf(x: float) -> float:
    return min(x, 0)  # a float and an int operand: the result's type would follow the values (no table row)


def powb(x: int) -> int:
    return x ** True  # a bool exponent: no table row (the int lowering itself would compute it)


def spin(x: int) -> int:
    t = 0
    i = 0
    while i < x:
        t = t + i
        i = i + 1
    return t


def raiser(x: int) -> int:
    if x > 2:
        raise ValueError("too big")
    return x


def inc_try(x: int) -> int:
    try:
        return x + 1
    except TypeError:
        return -1


def zdiv(x: int) -> int:
    return 10 // x


def nested_def(x: int) -> int:
    def h(y: int) -> int:
        return y + 1
    return h(x)


def band(x: int) -> int:
    return x and 7


def bmix(x: float) -> bool:
    return (x > 0.5) or (x < -5.0)
