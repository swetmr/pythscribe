"""Generated polars `String` columns for the polars entry's rows (`test_polars_str_entry.py`) and their main-vs-head
result dump.

The axes, crossed:
  * values: the edge catalogue for a str column ('' / ASCII / NUL / combining mark / non-BMP / BOM / ideographic
    space / full-width digit / digits) and lengths around the 12-byte boundary of an Arrow string view (11, 12, 13
    bytes; 12 and 13 bytes of two-byte characters; 40 bytes), each value rotated through every position;
  * missing rows: none, first, last, every other, all;
  * layout: one chunk, a slice of a longer column (a nonzero offset), several chunks (`rechunk=False`), a slice
    across chunks; plus the empty column and every one-row column.
A lone surrogate cannot reach this entry: polars refuses it when the Series is built (pinned in the test file).
Invalid UTF-8 reaches it through an unchecked PyCapsule import (`invalid_utf8_columns`).

  PYTHONPATH=.:tests/pythscribe/data_engine python -c "import _gen_polars_str as G; G.dump('OUT.json')"
  (every column x kernel x skip_nulls result through the engine)
"""
from __future__ import annotations

import json

VALUES = ["", "a", "\0", "é", "\U0001F600", "﻿x", "　", "５", "abcdefghijk", "abcdefghijkl",
          "abcdefghijklm", "\xe9" * 6, "\xe9" * 6 + "a", "\U0001F600" * 3, "x" * 40, "0123456789"]
NULLS = ("none", "first", "last", "alternate", "all")
LAYOUTS = ("single", "sliced", "chunked", "chunked_sliced")


def _with_nulls(vals: list, how: str) -> list:
    out = list(vals)
    for i in range(len(out)):
        if how == "all" or (how == "first" and i == 0) or (how == "last" and i == len(out) - 1) \
                or (how == "alternate" and i % 2 == 1):
            out[i] = None
    return out


def _layout(pl, vals: list, how: str):
    if how == "single":
        return pl.Series("s", vals, dtype=pl.String)
    if how == "sliced":
        pad = ["a padding row longer than twelve bytes"] * 3
        return pl.Series("s", pad + vals + ["tail"], dtype=pl.String)[3:3 + len(vals)]
    k1, k2 = len(vals) // 3, 2 * len(vals) // 3
    parts = [pl.Series("s", p, dtype=pl.String) for p in (vals[:k1], vals[k1:k2], vals[k2:])]
    if how == "chunked":
        return pl.concat(parts, rechunk=False)
    head = pl.Series("s", ["a dropped row longer than twelve bytes", None], dtype=pl.String)
    return pl.concat([head] + parts, rechunk=False)[2:]


def columns() -> list:
    """[(id, pl.Series)], deterministic."""
    import polars as pl

    out = []
    for layout in LAYOUTS:
        for nulls in NULLS:
            for k in range(len(VALUES)):
                vals = _with_nulls(VALUES[k:] + VALUES[:k], nulls)
                out.append((f"{layout}/{nulls}/{k}", _layout(pl, vals, layout)))
    out.append(("empty", pl.Series("s", [], dtype=pl.String)))
    for i, v in enumerate(VALUES + [None]):
        out.append((f"one/{i}", pl.Series("s", [v], dtype=pl.String)))
    return out


def invalid_utf8_columns() -> list:
    """[(id, pl.Series)]: polars `String` columns holding bytes that are not UTF-8 (polars does not validate a
    PyCapsule import): a bad row after a good one, a surrogate's encoding, a truncated character, a character split
    across two rows (each row invalid, the concatenation valid), a bad row after a null, a long bad row and a bad row
    in a second chunk."""
    import polars as pl
    from array import array

    from pythscribe.data import layout as L
    from pythscribe.data._cdata import ExportedArray
    from pythscribe.data._normalize import pack_bits

    cases = {"bad_start": [b"ok", b"\xff"], "surrogate": [b"ok", b"\xed\xa0\x80"], "truncated": [b"ok", b"ab\xc3"],
             "split_char": [b"x\xc3", b"\xa9y"], "after_null": [None, b"\xff", b"fine"],
             "long_bad": [b"a valid row longer than twelve", b"an invalid row \xff longer than twelve"]}
    def series(rows):
        data = b"".join(r for r in rows if r is not None)
        ends, p = [0], 0
        for r in rows:
            p += len(r) if r is not None else 0
            ends.append(p)
        valid = [r is not None for r in rows]
        validity = None if all(valid) else pack_bits(valid)
        return pl.Series(ExportedArray(L.UTF8, len(rows), data, validity, array("i", ends).tobytes()))

    out = [(f"invalid/{k}", series(rows)) for k, rows in cases.items()]
    # a bad row in a second chunk (the generic read refuses each chunk on its own)
    out.append(("invalid/second_chunk", pl.concat([series([b"ok", b"fine"]), series([b"x", b"\xff"])], rechunk=False)))
    return out


def stop_point_columns() -> list:
    """[(id, pl.Series)]: multi-chunk columns (`rechunk=False`) placing each way a read can end at each chunk position.
    The chunk kinds: valid short rows; valid rows with nulls; a one-row chunk (short, null, or over 40 bytes); a chunk
    with an invalid row (`invalid_utf8_columns`); a chunk with a row over `POLARS_ROW_BYTES` (one of 40 bytes past
    it); an empty chunk. Each special chunk is placed first, in the middle and last among valid chunks, so a read can
    stop (refuse or decline) at the first, a middle or the last chunk, and a valid column has one-row and null
    chunks anywhere."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    def ser(vals):
        return pl.Series("s", vals, dtype=pl.String)

    valid = {"short": ser(["ab", "a row longer than twelve bytes", "é", ""]),
             "nulls": ser([None, "x", None, "a second row longer than twelve"]),
             "one_short": ser(["q"]), "one_null": ser([None]), "one_wide": ser(["w" * 41]), "empty": ser([])}
    bad = dict(invalid_utf8_columns())
    special = dict(valid)
    special.update({"invalid_" + k.split("/")[1]: v for k, v in bad.items() if k != "invalid/second_chunk"})
    row_bytes = getattr(R, "POLARS_ROW_BYTES", 1 << 22)  # (a reader without the native read: the shipped bound)
    special["oversized"] = ser(["o" * (row_bytes + 40), "p"])
    out = []
    for name, chunk in special.items():
        for where, parts in (("first", [chunk, valid["short"], valid["nulls"]]),
                             ("middle", [valid["nulls"], chunk, valid["short"]]),
                             ("last", [valid["short"], valid["one_short"], chunk])):
            out.append((f"stop/{name}/{where}", pl.concat(parts, rechunk=False)))
    return out


def kernels() -> list:
    """[(name, return dtype name, constants)] of `str_entry_kernels`."""
    return [("same_text", "String", ()), ("n_chars", "Int64", ()), ("has_digit", "Boolean", ()),
            ("tagged", "String", ("<",)), ("or_none", "String", ())]


def results() -> dict:
    """Every generated column x kernel x skip_nulls through the polars entry: the values and dtype, or the
    exception type and reason. `map_batches` when the kernel takes no constant, the direct call otherwise."""
    import polars as pl

    import str_entry_kernels as K
    from pythscribe import wasm

    out = {}
    for cid, s in columns() + invalid_utf8_columns() + stop_point_columns():
        for name, rd, consts in kernels():
            for skip in (True, False):
                u = wasm(getattr(K, name), fallback="raise", skip_nulls=skip)
                try:
                    if consts:
                        got = u(s, *consts)
                    else:
                        got = s.to_frame().select(pl.col("s").map_batches(u, return_dtype=getattr(pl, rd))).to_series()
                    r = ["ok", str(got.dtype), got.to_list()]
                except Exception as e:  # noqa: BLE001 -- the refusal is the observable
                    r = ["raise", type(e).__name__, getattr(e, "reason", None), getattr(e, "row", None), str(e)]
                out[f"{cid}|{name}|skip={skip}"] = r
    return out


def dump(path: str) -> None:
    """`results()` as JSON (the main-vs-head comparison runs this on each tree and compares the files)."""
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(results(), fh, ensure_ascii=True, indent=0, sort_keys=True)
