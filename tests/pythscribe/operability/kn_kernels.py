"""A.7a O1.1: the KN kernels (pricing + scheduling), defined ONCE, here; every cell imports them (I1)."""
from pythscribe import wasm


@wasm
def price_cents(base: int, qty: int, discount_pct: int) -> int:
    gross = base * qty
    return gross - (gross * discount_pct) // 100


@wasm
def per_unit(total: int, qty: int) -> int:
    return total // qty


@wasm
def tax_total(subtotal: float, rate: float) -> float:
    return subtotal * (1.0 + rate)


@wasm
def is_bookable(slot: int, open_h: int, close_h: int) -> bool:
    return open_h <= slot and slot < close_h


@wasm
def first_free(busy: list[int], start: int, close_h: int) -> int:
    s = start
    while s < close_h:
        hit = False
        for b in busy:
            if b == s:
                hit = True
        if not hit:
            return s
        s = s + 1
    return -1


KN = (price_cents, per_unit, tax_total, is_bookable, first_free)
