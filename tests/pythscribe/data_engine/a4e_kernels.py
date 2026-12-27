"""A.4 A4-E kernels (specs/22-10-26-lib-a4-string-subset validation §S, V-A4-11/12/13/16; plans/PLAN_a4e.md).

Undecorated module-level defs: the engine compiles each from its own source (`wasm(f)`, `engine=wasm`), and the
CPython oracle runs the same functions (`engine="python"`).
"""
from __future__ import annotations


# ---- §S: the structural flagship twin and the S-2 kernel ------------------------------------------------------
def clean_phone_s(raw: str) -> str | None:
    try:
        digits = "".join(c for c in raw.strip(" \t") if c in "0123456789")
        if len(digits) == 10:
            return f"+1-{digits[:3]}-{digits[3:6]}-{digits[6:]}"
        return None
    except (ValueError, AttributeError):
        return None


def mask_s(raw: str) -> str | None:
    if isinstance(raw, str) and len(raw) > 2:
        return raw[:2] + "*" * (len(raw) - 2)
    return None


# the row twins (`df.apply(axis=1, engine=wasm)`): the same bodies over a projected field
def clean_row_s(row) -> str | None:
    raw = row["phone"]
    try:
        digits = "".join(c for c in raw.strip(" \t") if c in "0123456789")
        if len(digits) == 10:
            return f"+1-{digits[:3]}-{digits[3:6]}-{digits[6:]}"
        return None
    except (ValueError, AttributeError):
        return None


def mask_row_s(row) -> str | None:
    raw = row["phone"]
    if isinstance(raw, str) and len(raw) > 2:
        return raw[:2] + "*" * (len(raw) - 2)
    return None


# ---- V-A4-11: the R-A2-5a string cells on the observed object -------------------------------------------------
def n_s(raw: str) -> int:
    if not raw:
        return -2
    try:
        return len(raw.strip(" "))
    except AttributeError:
        return -1


def u(raw: str) -> str:
    return str(raw or "x")


def u2(raw: str) -> str:
    v = raw or "x"
    w = v
    return str(w)


def c_truth(raw: str) -> int:
    return 1 if raw else 0


def c_not(raw: str) -> bool:
    return not raw


def c_bool(raw: str) -> bool:
    return bool(raw)


def c_eq(raw: str) -> bool:
    return raw == ""


def c_ne(raw: str) -> bool:
    return raw != "ab"


def c_self_eq(raw: str) -> bool:
    return raw == raw


def c_is_none(raw: str) -> bool:
    return raw is None


def c_is_not_none(raw: str) -> bool:
    return raw is not None


def c_str(raw: str) -> str:
    return str(raw)


def c_fstr(raw: str) -> str:
    return f"<{raw}>"


def c_in_tuple(raw: str) -> bool:
    return raw in ("", "n/a")


def c_not_in_list(raw: str) -> bool:
    return raw not in ["", "n/a"]


def c_dash_in(raw: str) -> bool:
    return "-" in raw


def c_in_str(raw: str) -> bool:
    return raw in "abc"


def c_or(raw: str) -> str:
    return str(raw or "x")


def c_and(raw: str) -> str:
    return f"{raw and 'y'}"


def c_len(raw: str) -> int:
    return len(raw)


def c_method(raw: str) -> str:
    return raw.strip("x")


def c_method_caught(raw: str) -> int:
    try:
        return len(raw.replace("a", "b"))
    except AttributeError:
        return -1


def c_add(raw: str) -> str:
    return raw + "x"


def c_lt(raw: str) -> bool:
    return raw < "m"


def c_index(raw: str) -> str:
    return raw[0]


def c_slice(raw: str) -> str:
    return raw[1:]


def c_iter(raw: str) -> int:
    n = 0
    for _ in raw:
        n += 1
    return n


def c_ord(raw: str) -> int:
    return ord(raw)


def c_isinstance_str(raw: str) -> bool:
    return isinstance(raw, str)


def c_isinstance_float(raw: str) -> bool:
    return isinstance(raw, float)


def c_isinstance_none(raw: str) -> bool:
    return isinstance(raw, (int, type(None)))


def c_return(raw: str) -> str | None:
    return raw


def c_merge(raw: str, other: str) -> str:
    # a selected operand through a local (T7) with a str constant on the other side
    w = raw or other
    return str(w)


# every cell kernel, for the per-kind table (name -> function)
CELLS = {f.__name__: f for f in (
    c_truth, c_not, c_bool, c_eq, c_ne, c_self_eq, c_is_none, c_is_not_none, c_str, c_fstr, c_in_tuple,
    c_not_in_list, c_dash_in, c_in_str, c_or, c_and, c_len, c_method, c_method_caught, c_add, c_lt, c_index,
    c_slice, c_iter, c_ord, c_isinstance_str, c_isinstance_float, c_isinstance_none, c_return, n_s, u, u2)}


# ---- review a4e r1 B1 / B2: the operator is modelled after BOTH operands (the review's reproductions) -------------
def f1(raw: str) -> str:
    try:
        return raw + raw
    except TypeError:
        return "T"


def f2(raw: str) -> str:
    try:
        if raw < raw:
            return "lt"
        return "nlt"
    except TypeError:
        return "T"


def f3(raw: str) -> str:
    try:
        v = raw
        return str(raw + v)
    except TypeError:
        return "T"


def f4(raw: str) -> str:
    try:
        if raw <= raw:
            return "le"
        return "nle"
    except TypeError:
        return "T"


def j2(raw: str) -> str:
    s = "ab"
    try:
        if raw < s[9 + len(s)]:
            return "lt"
        return "ge"
    except IndexError:
        return "I"
    except TypeError:
        return "T"


def j3(raw: str) -> str:
    s = "ab"
    try:
        return raw[s.index("z")]
    except ValueError:
        return "V"
    except TypeError:
        return "T"


def j4(raw: str) -> str:
    s = "ab"
    try:
        return raw[s.index("z"):]
    except ValueError:
        return "V"
    except TypeError:
        return "T"


def j5(raw: str) -> str:
    s = "ab"
    try:
        return raw[:s.index("z")]
    except ValueError:
        return "V"
    except TypeError:
        return "T"


def j6(raw: str) -> str:
    s = "ab"
    try:
        if raw >= s + s[9 + len(s)]:
            return "ge"
        return "lt"
    except IndexError:
        return "I"
    except TypeError:
        return "T"


def j7(raw: str) -> str:  # the review's inferred `+` arm, run here
    s = "ab"
    try:
        x = raw + s[9 + len(s)]
        return x
    except IndexError:
        return "I"
    except TypeError:
        return "T"


def j8(raw: str) -> str:
    s = "ab"
    if raw < s[9 + len(s)]:
        return "lt"
    return "ge"


def up(raw: str) -> str:
    if raw:
        return raw + raw
    return "e"


def a2(row) -> str:
    try:
        return str(row["a"] + row["b"])
    except TypeError:
        return "T"


def a3(row) -> str:
    try:
        if row["a"] < row["b"]:
            return "lt"
        return "nlt"
    except TypeError:
        return "T"


# a display element that raises is evaluated first in CPython, so the `in` cell must not answer without it
def in_raising(raw: str) -> str:
    s = "ab"
    try:
        if raw in (s[9 + len(s)], "x"):
            return "y"
        return "n"
    except IndexError:
        return "I"


def in_names(raw: str) -> str:  # the positive twin: elements that cannot raise stay admitted
    s = "ab"
    if raw in (s, "x"):
        return "y"
    return "n"


# a consumer of the kind alone still evaluates the selected arm's value (it may raise)
def kind_arm(raw: str) -> str:
    s = "ab"
    try:
        if (raw + "x" if s else raw) is None:
            return "none"
        return "some"
    except TypeError:
        return "T"


def kind_arm_isinstance(raw: str) -> str:
    s = "ab"
    try:
        if isinstance(raw + "x" if s else raw, float):
            return "float"
        return "other"
    except TypeError:
        return "T"


# ---- S1: a method chain on a slot value ---------------------------------------------------------------------------
def ch1(raw: str) -> str:
    return raw.strip(" ").replace("a", "b")


def ch2(raw: str) -> int:
    return raw.strip(" ").count("a")


def ch3(raw: str) -> str:
    return raw.split(",")[0].strip(" ")


# S2 / S3: the named refusals
def s_int_text(raw: str, a: int) -> str:
    return f"v{a}"


def s_len_text(raw: str) -> str:
    return str(len(raw))


def s_reads_like_a_row(raw: str) -> str:
    try:
        return raw[99]
    except IndexError:
        return "I"


# every kernel of the review's B1 / B2 reproductions, for the per-kind table
OPERAND_CELLS = {f.__name__: f for f in (f1, f2, f3, f4, j2, j3, j4, j5, j6, j7, j8, up, ch1, ch2, ch3, in_names, kind_arm,
                                               kind_arm_isinstance)}


# ---- the str-result memory row (test_a4e_memory.py alone: a shared kernel would keep its sandbox) --------------------
def mem_triple(raw: str) -> str:
    return raw + raw + raw


# ---- V-A4-13: the per-row memory bound -------------------------------------------------------------------------
def t_mem(raw: str) -> str:
    x = "-".join(raw.split(" ")) * 8
    return x[-4:]


def mem_len(raw: str) -> int:  # test_a4e_memory.py only: its small-sandbox kernel must not be shared
    return len(raw)


# ---- V-A4-12: a str result with a missing row and a constant ---------------------------------------------------
def tag2(raw: str, sep: str) -> str | None:
    if not isinstance(raw, str):
        return None
    if raw == "":
        return None
    return raw + sep + "é"


def none_always(raw: str) -> str | None:
    return None


def merge_row(row) -> str:
    # T-23 (Fable r2): a local merged from two str fields whose slots differ in missing kind (nan / None)
    w = row["a"] or row["b"]
    return str(w)