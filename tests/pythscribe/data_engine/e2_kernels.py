"""E2 (number to text on the engine path) kernels: module-level, so the engine reads their source."""
from __future__ import annotations

from pythscribe import wasm


# ---- the E2 probes (the denplan corpus' ids, re-stated here)
def percent_fmt(x: float) -> str:  # rs.percent_fmt
    return f"{x * 100:.1f}%"


def row_fstring(row) -> str:  # rs.row_fstring
    return f"{row['name']}: {row['qty']} x {row['price']:.2f}"


def str_of_int(n: int) -> str:  # rs.str_of_int
    return str(n)


def dfmap_len_str(x: float) -> int:  # doc.pd.dfmap_len_str
    return len(str(x))


def fstr_spec(x: float) -> str:  # strb.fstr_spec
    return f"{x:>10.3f}"


def fstr_int_spec(n: int) -> str:  # strb.fstr_int_spec
    return f"{n:05d}"


# ---- numeric signature, text built in the body (E2.2a)
def len_fstr(x: float) -> int:
    return len(f"{x:.2f}")


def str_eq(n: int) -> bool:
    return str(n) == "5"


def fstr_lt(x: float) -> bool:
    return f"{x}" < "1"


def fold_opt(x: float) -> int:  # control (g)
    s = str(x) if x > 0 else None
    return -1 if s is None else len(s)


def raising_fields(n: int, x: float) -> str:  # V-R3-2 / B-2: the first field raises
    # (`float / int`: on the text scope's inclusion list; an int `//` is not -- `-2**63 // -1` leaves int64 -- and is
    # routed: `raising_fields_routed`)
    return f"{1.0 / n}{x}"


def raising_fields_routed(n: int, x: float) -> str:  # e2build3: an int `//` of a text kernel is routed
    return f"{1 // n}{x}"


def ordered_fields(a: int, b: float) -> str:  # B-2: assembly order
    return f"{a}-{b}"


def row_len_str(row) -> int:  # W2
    return len(str(row["a"]))


def row_plus_one(row) -> int:  # W1 (bytes = main's)
    return row["a"] + 1


def row_repr(row) -> str:  # the NumPy rule: refused
    return repr(row["a"])


def row_str(row) -> str:  # admitted: the NumPy scalar's str is the Python scalar's
    return str(row["a"])


def opt_ret(x: int) -> int | None:  # N2: a non-plain return slot (m3_kernels.py's `g`)
    return None if x < 0 else x


def num_ret(x: float) -> float:  # N1 subject: plain lanes, the export is REQUIRED
    return x * 2.0 + 1.0


def wide(x: float) -> int:  # V-R3-1: each row's working memory ~ 500 bytes
    return len(f"{x:>500}")


# ---- helpers (plan A-4, V-R3-3)
@wasm
def h_text(x: float) -> str:
    return f"{x}"


def calls_text_helper(x: float) -> int:
    return len(h_text(x))


@wasm
def h_len(x: float) -> int:
    return len(str(x))


def calls_numeric_helper(x: float) -> int:
    return h_len(x) + 1


def row_calls_numeric_helper(row) -> int:
    return h_len(row["a"]) + 1


def upper_len(x: float) -> int:  # A-3: the UCD
    return len(str(x).upper())


def slot_fstr(x: float) -> str:  # control (c): a missing-value slot used directly as a format field
    return f"{x}"


def opt_float(x: float) -> float | None:  # N2: float lane, Optional float return
    return None if x < 0 else x * 0.5


def opt_bool(b: bool) -> bool | None:  # N2: bool argument, Optional bool return
    return None if b else False


def square(x: int) -> int:  # the export route: an int64 overflow is a DATA refusal
    return x * x


def inv(x: int) -> int:  # the export route: the kernel raises (CPython's exception replayed)
    return 1 // x


class Box:
    pass


def not_compilable(x: float) -> float:  # a compile refusal (a class instance)
    return x if Box() else 0.0
