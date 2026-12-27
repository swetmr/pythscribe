"""Kernels of the Spark Tier-1 tests (importable, so the Spark workers load them by reference)."""
import re


def payoff(balance: float) -> float:
    months = 0
    b = balance * 100.0 + 1000.0
    while b > 0.0 and months < 600:
        b = b * 1.01 - 50.0
        months += 1
    return float(months)


def luhn(card: str) -> bool:
    total = 0
    n = len(card)
    for i in range(n):
        d = ord(card[n - 1 - i]) - 48
        if i % 2 == 1:
            d = d * 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


# ---- the conformance rows (the same kernels as m3_kernels: value, raise, overflow, None slot)
def dbl(x: float) -> float:
    return x * 2.0


def zdiv(x: int) -> int:
    return 10 // x


def sq(x: int) -> int:
    return x * x


def kind(x) -> int:
    if x is None:
        return 2
    return 0


# ---- the edge sweep (one kernel per observable: identity, arithmetic, comparison, sign, str)
def f_ident(x: float) -> float:
    return x


def f_neg(x: float) -> float:
    return -x


def f_half(x: float) -> float:
    return x * 0.5 - 1.0


def f_pos(x: float) -> bool:
    return x > 0.0


def f_inv(x: float) -> float:
    return 1.0 / x


def i_ident(x: int) -> int:
    return x


def i_inc(x: int) -> int:
    return x + 1


def i_mod(x: int) -> int:
    return x % 7 - x // 3


def i_odd(x: int) -> bool:
    return x % 2 == 1


def b_not(x: bool) -> bool:
    return not x


def s_len(x: str) -> int:
    return len(x)


def s_last(x: str) -> int:
    return ord(x[-1])


def s_ident(x: str) -> str:
    return x


def s_pre(x: str) -> str:
    return "<" + x + ">"


# ---- refused kernels (no compilable form: the fallback contract)
def uses_re(x: str) -> bool:
    return re.match(r"\d", x) is not None


# ---- unannotated (no compile unit's return lane: the engine falls back; returnType alone types the column)
def twice(x):
    return x * 2


def opt_half(x) -> float | None:  # a union return annotation (the driver rows' reader axis)
    return x * 0.5


def opt_half_text(x):
    return x * 0.5


# the same union in its text form (`from __future__ import annotations` writes every annotation so): read by its first
# member, where the object form above reads as `Union` on Python 3.14 (no lane)
opt_half_text.__annotations__ = {"return": "float | None"}


def show(x) -> str:
    return str(x)
