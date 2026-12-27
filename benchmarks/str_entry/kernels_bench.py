"""String kernels of the engine's per-entry cost benchmark: the same three K1 UDFs on pandas `str`, pandas
`string[pyarrow]` and polars `String`.

`same_text` returns its input, so its time is the entry's own cost (read, crossing, assemble); `clean_phone` builds
a string; `luhn_ok` indexes characters and does integer arithmetic. `scale` is the numeric control."""
from __future__ import annotations


def same_text(raw: str) -> str:
    return raw


def clean_phone(raw: str) -> str | None:
    try:
        digits = "".join(c for c in raw.strip(" \t") if c in "0123456789")
        if len(digits) == 10:
            return f"+1-{digits[:3]}-{digits[3:6]}-{digits[6:]}"
        return None
    except (ValueError, AttributeError):
        return None


def luhn_ok(card: str) -> bool:
    total = 0
    n = len(card)
    for i in range(n):
        d = ord(card[n - 1 - i]) - 48
        if i % 2 == 1:
            d = d * 2
            if d > 9:
                d = d - 9
        total = total + d
    return total % 10 == 0


def scale(x: float) -> float:
    y = x * 1.5 - 2.0
    if y < 0.0:
        return -y
    return y
