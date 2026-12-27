"""Numeric UDF bodies for the PyFlink entry tests (test_flink_entry.py, test_flink_job.py, flink_job.py).

Each is an ELEMENT function: the scalar form calls it per row, the vectorised form maps it over the batch's Series.
An engine kernel declares its return type, so each body exists in the int / float / bool variant a column needs; the
generator (`flink_job.cells`) keeps a (kernel, column, form) cell only where the plain function returns one kind on
every row the form hands it, and the tests assert that every kept cell compiled (never a fallback)."""
import datetime
import decimal


def dbl(x: float) -> float:
    return x * 2.5


def loop(x: float) -> float:
    t = 0.0
    for i in range(8):
        t = t * 0.5 + x
    return t


def absf(x: float) -> float:
    return abs(x)


def sgn(x: float) -> float:
    return 1.0 if x > 0 else (-1.0 if x < 0 else x)


def tofloat(x: int) -> float:
    return float(x)


def toint(x: float) -> int:
    return int(x)


def bsel(x: bool) -> int:
    return 7 if x else -7


def poly_f(x: float) -> float:
    return x * x - 3.0 * x + 1.0


def absneg_f(x: float) -> float:
    return x if x > 0 else -x


def clamp_f(x: float) -> float:
    return x if -5.0 <= x <= 5.0 else (5.0 if x > 5.0 else -5.0)


def fdiv_f(x: float) -> float:
    return x // 3.0


def fmod_f(x: float) -> float:
    return x % 7.0


def neg_f(x: float) -> float:
    return -x


def poly_i(x: int) -> int:
    return x * x - 3 * x + 1


def absneg_i(x: int) -> int:
    return x if x > 0 else -x


def clamp_i(x: int) -> int:
    return x if -5 <= x <= 5 else (5 if x > 5 else -5)


def fdiv_i(x: int) -> int:
    return x // 3


def fmod_i(x: int) -> int:
    return x % 7


def neg_i(x: int) -> int:
    return -x


def big(x: float) -> bool:
    return x > 100


def bnot(x: bool) -> bool:
    return not x


def dbl_n(x: float | None) -> float:
    if x is None:
        return -1.0
    return x * 2.5


def zdiv(x: int) -> int:
    return 10 // x


def none_neg(x: float) -> float | None:
    if x < 0:
        return None
    return x


def as_str(x: int) -> str:
    return str(x)


def as_str_refused(x: int) -> str:
    """`as_str`'s result through a dict display: a kernel the engine compiler refuses (a dict display is not an
    engine kernel form), the fixture of the compile-refusal, fallback and remembered-refusal tests."""
    d = {0: str(x)}
    return d[0]


def lbl(x: float) -> str:
    return "pos" if x > 0 else "neg"


def sq0(x: int) -> int:
    return x * x // (x - x)


def add2(x: float, y: float) -> float:
    return x + 2.0 * y


# bodies for the REFUSED kinds (they run on CPython; the entry must refuse them loudly)
def strlen(x: str) -> int:
    return len(x)


def dec_float(x: decimal.Decimal) -> float:
    return float(x) * 2.0


def ts_year(x: datetime.datetime) -> int:
    return x.year


EQUAL_KERNELS = [dbl, loop, absf, sgn, tofloat, toint, bsel, poly_f, absneg_f, clamp_f, fdiv_f, fmod_f, neg_f,
                 poly_i, absneg_i, clamp_i, fdiv_i, fmod_i, neg_i, big, bnot, dbl_n]
