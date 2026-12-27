"""In-kernel string operation kernels: every form whose WASM lowering is specialised for speed (membership, character
iteration, the byte copies under join / slice / strip / pad / repeat / replace / split / partition / concat / f-string),
each a one-column kernel `f(raw: str) -> ...` so it runs through `engine=wasm` on every host."""
from __future__ import annotations


# --- membership (literal haystacks: ASCII set arm; any other haystack: the helper)
def in_digits(raw: str) -> int:
    n = 0
    for c in raw:
        if c in "0123456789":
            n += 1
    return n


def notin_digits(raw: str) -> int:
    n = 0
    for c in raw:
        if c not in "0123456789":
            n += 1
    return n


def in_empty_lit(raw: str) -> int:
    n = 0
    for c in raw:
        if c in "":
            n += 1
    return n + (1 if raw in "" else 0)


def in_nul_del(raw: str) -> int:
    n = 0
    for c in raw:
        if c in "\x00\x7f?@`":
            n += 1
    return n


def in_all_ascii_edges(raw: str) -> int:
    # bytes 0, 63, 64, 127 sit at the two halves' edges of the 128-bit set
    n = 0
    for c in raw:
        if c in "\x00?@\x7f":
            n += 1
    return n


def in_nonascii_lit(raw: str) -> int:
    n = 0
    for c in raw:
        if c in "aé５😀":
            n += 1
    return n


def whole_in_lit(raw: str) -> bool:
    return raw in "0123456789abc"


def lit_multi_in_raw(raw: str) -> int:
    return (1 if "ab" in raw else 0) + (2 if "é" in raw else 0) + (4 if "😀" in raw else 0) + \
        (8 if "" in raw else 0) + (16 if "5" in raw else 0) + (32 if "\x00" in raw else 0)


def self_in(raw: str) -> int:
    return (1 if raw in raw else 0) + (2 if raw[1:3] in raw else 0) + (4 if raw[:1] in raw[1:] else 0) + \
        (8 if raw[-2:] in raw[:-1] else 0) + (16 if raw not in raw[1:] else 0)


def notin_raw(raw: str) -> bool:
    return "xyz" not in raw


# --- iteration (the one-character cache) in every loop form
def iter_count(raw: str) -> int:
    n = 0
    for c in raw:
        n += 1
    return n


def iter_join(raw: str) -> str:
    return "".join(c for c in raw)


def iter_join_sep(raw: str) -> str:
    return "-".join(c for c in raw)


def iter_join_digits(raw: str) -> str:
    return "".join(c for c in raw if c in "0123456789")


def iter_listcomp(raw: str) -> str:
    xs = [c for c in raw if c != " "]
    return "|".join(xs)


def iter_concat(raw: str) -> str:
    out = ""
    for c in raw:
        out += c
        out += c
    return out


def iter_nested(raw: str) -> int:
    n = 0
    for c in raw:
        for d in raw[:3]:
            if c == d:
                n += 1
    return n


def iter_two_loops(raw: str) -> str:
    a = ""
    for c in raw:
        if c == "a":
            a += "A"
        else:
            a += c
    b = ""
    for c in a:
        b += c
    return b


def iter_break_else(raw: str) -> int:
    n = 0
    for c in raw:
        if c == "5":
            break
        n += 1
    else:
        n = -1
    return n


def iter_reversed_slice(raw: str) -> str:
    return "".join(c for c in raw[::-1])


def iter_eq_ord(raw: str) -> int:
    t = 0
    for c in raw:
        t = t * 31 % 1000003 + ord(c)
    return t


def iter_join_str(raw: str) -> str:
    # a str where a list of its characters is expected (its code-point list)
    return "-".join(raw)


def iter_in_list(raw: str) -> int:
    n = 0
    for c in raw:
        if c in ["a", "5", "é", "😀"]:
            n += 1
    return n


def iter_compare(raw: str) -> int:
    n = 0
    for c in raw:
        if c < "a":
            n += 1
        if c == "é":
            n += 100
    return n


# --- the byte copies under every helper that copies
def j_strip(raw: str) -> str:
    return raw.strip(" \t")


def j_slices(raw: str) -> str:
    return raw[:3] + "|" + raw[3:6] + "|" + raw[6:] + "|" + raw[::2] + "|" + raw[1:-1]


def j_fstring(raw: str) -> str:
    return f"+1-{raw[:3]}-{raw[3:6]}-{raw[6:]}"


def j_replace(raw: str) -> str:
    return raw.replace("a", "bb").replace("5", "")


def j_pad(raw: str) -> str:
    return raw.center(40, "*") + raw.ljust(35) + raw.rjust(3) + raw.zfill(34)


def j_repeat(raw: str) -> str:
    return raw * 3


def j_split(raw: str) -> str:
    return "/".join(raw.split("-"))


def j_partition(raw: str) -> str:
    a, s, b = raw.partition("5")
    return b + s + a


def j_join_list(raw: str) -> str:
    return ", ".join([raw, raw[:1], "", raw])


def j_affix(raw: str) -> str:
    return raw.removeprefix("ab").removesuffix("c")


def j_getitem(raw: str) -> str:
    if len(raw) == 0:
        return ""
    return raw[0] + raw[-1] + raw[len(raw) // 2]


def clean_phone(raw: str) -> str | None:
    try:
        digits = "".join(c for c in raw.strip(" \t") if c in "0123456789")
        if len(digits) == 10:
            return f"+1-{digits[:3]}-{digits[3:6]}-{digits[6:]}"
        return None
    except (ValueError, AttributeError):
        return None


KERNELS = [in_digits, notin_digits, in_empty_lit, in_nul_del, in_all_ascii_edges, in_nonascii_lit, whole_in_lit,
           lit_multi_in_raw, self_in, notin_raw, iter_count, iter_join, iter_join_sep, iter_join_digits,
           iter_listcomp, iter_concat, iter_nested, iter_two_loops, iter_break_else, iter_reversed_slice,
           iter_eq_ord, iter_compare, iter_join_str, iter_in_list, j_strip, j_slices, j_fstring, j_replace, j_pad,
           j_repeat, j_split, j_partition, j_join_list, j_affix, j_getitem, clean_phone]


# --- the code-point-length rejection (`len1 < len2` before any search): the needle has ONE more code point than the
# row and, on a row of wide code points, fewer bytes. Every operation that searches has one kernel; a row is cheap
# only if the operation rejects on code points (CPython: PyUnicode_Contains, split / rsplit, PyUnicode_Partition /
# PyUnicode_RPartition, replace, any_find_slice, tailmatch, count).
def cpl_in(raw: str) -> bool:
    return ("a" * (len(raw) + 1)) in raw


def cpl_not_in(raw: str) -> bool:
    return ("a" * (len(raw) + 1)) not in raw


def cpl_find(raw: str) -> int:
    return raw.find("a" * (len(raw) + 1))


def cpl_rfind(raw: str) -> int:
    return raw.rfind("a" * (len(raw) + 1))


def cpl_count(raw: str) -> int:
    return raw.count("a" * (len(raw) + 1))


def cpl_startswith(raw: str) -> bool:
    return raw.startswith("a" * (len(raw) + 1))


def cpl_endswith(raw: str) -> bool:
    return raw.endswith("a" * (len(raw) + 1))


def cpl_split(raw: str) -> int:
    return len(raw.split("a" * (len(raw) + 1)))


def cpl_rsplit(raw: str) -> int:
    return len(raw.rsplit("a" * (len(raw) + 1), 1))


def cpl_partition(raw: str) -> str:
    return raw.partition("a" * (len(raw) + 1))[1]


def cpl_rpartition(raw: str) -> str:
    return raw.rpartition("a" * (len(raw) + 1))[1]


def cpl_replace(raw: str) -> int:
    return len(raw.replace("a" * (len(raw) + 1), "b"))


CPLEN_KERNELS = [cpl_in, cpl_not_in, cpl_find, cpl_rfind, cpl_count, cpl_startswith, cpl_endswith, cpl_split,
                 cpl_rsplit, cpl_partition, cpl_rpartition, cpl_replace]
