"""Kernels of the spine M6 paired controls (`test_e11_controls.py`). The engine compiles each from this file's source,
so every kernel is a module-level def."""
from __future__ import annotations


# ---- V-A1-2: the engine-registered equality (a fault compiles `+ 2` for these `+ 1`s)
def inc(x: int) -> int:
    return x + 1


def inc_f(x: float) -> float:
    return x + 1


def inc_row(row) -> int:
    return row["a"] + 1


# ---- V-A2-5d: a refusal is never caught by user code. `s + "a"` on a pd.NA slot propagates NA in pandas, which the
# engine refuses (D-3); the oracle goes on to `NA > "b"` -> NA and `bool(NA)` -> TypeError, which its handler
# catches (-1). The numeric twin (`na_plus`, m4_kernels) is a compile refusal until M1b.
def na_plus_s(s: str) -> int:
    try:
        return 1 if s + "a" > "b" else 0
    except Exception:
        return -1


def na_plus_s_bare(s: str) -> int:
    try:
        return 1 if s + "a" > "b" else 0
    except:  # noqa: E722  (the spec's bare-`except:` leg)
        return -1


def na_plus_row(row) -> int:
    try:
        return 1 if row["x"] + "a" > "b" else 0
    except Exception:
        return -1


def na_plus_row_bare(row) -> int:
    try:
        return 1 if row["x"] + "a" > "b" else 0
    except:  # noqa: E722
        return -1


# ---- V-A2-9b: the observation probe. An Int64 column with an NA is observed as float under Series.map, so 2**53 + 1
# rounds to 2**53 and the exact int comparison is False; a chunk classified alone (no NA in it) observes an int, and
# the comparison is True. A numeric kernel: it compiles without a number-to-text codec in the engine module.
def lane_probe(x: float) -> bool:
    return x == 9007199254740993
