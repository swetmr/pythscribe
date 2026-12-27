"""K1 string kernels for the polars `String` entry rows (`test_polars_str_entry.py`): one per result lane."""
from __future__ import annotations


def same_text(raw: str) -> str:
    return raw


def n_chars(raw: str) -> int:
    return len(raw)


def has_digit(raw: str) -> bool:
    for c in raw:
        if c in "0123456789":
            return True
    return False


def tagged(raw: str, tag: str) -> str:
    return tag + raw + tag


def or_none(raw: str | None) -> str | None:
    if raw is None:
        return "<none>"
    if raw == "":
        return None
    return raw[::-1]


def row_len(row) -> int:
    return len(row["s"])
