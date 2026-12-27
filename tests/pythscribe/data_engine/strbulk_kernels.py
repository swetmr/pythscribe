"""K1 / K2 string kernels for the bulk string boundary rows (`test_strbulk_*.py`), one per result shape."""
from __future__ import annotations


def same_text(raw: str) -> str:
    return raw


def clean_phone(raw: str) -> str:
    out = ""
    for c in raw:
        if c in "0123456789":
            out += c
    return out


def luhn_ok(raw: str) -> bool:
    total = 0
    alt = False
    for c in raw[::-1]:
        if c in "0123456789":
            d = ord(c) - 48
            if alt:
                d = d * 2
                if d > 9:
                    d -= 9
            total += d
            alt = not alt
    return total % 10 == 0


def empty_none(raw: str) -> str | None:
    if raw == "":
        return None
    return raw


def always_none(raw: str) -> str | None:
    return None


def opt_text(raw: str | None) -> str | None:
    if raw is None:
        return None
    return raw + "!"


def tag(raw: str, t: str) -> str:
    return t + raw + t


def row_text(row) -> str:
    return row["s"]


def row_join(row) -> str:
    return row["s"] + "|" + row["t"]


def row_empty_none(row) -> str | None:
    if row["s"] == "":
        return None
    return row["s"]


def row_len(row) -> int:
    return len(row["s"])


def n_or_none(raw: str) -> int | None:
    if raw == "":
        return None
    return len(raw)


def row_len_or_none(row) -> int | None:
    if row["s"] == "":
        return None
    return len(row["s"])
