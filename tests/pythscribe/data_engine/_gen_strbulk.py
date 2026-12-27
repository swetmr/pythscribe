"""Generated cells of the pandas string entries over every string storage: the bulk string boundary (Arrow-backed
columns read and their str results built column-at-once) must leave every observable of every cell as the row-by-row
path gives it, and must leave the other storages on the row-by-row path.

The axes, crossed:
  * storage: pandas `str` (pyarrow storage), `string[pyarrow]`, `string[python]`, `str` with python storage, `object`;
  * chunking: one Arrow chunk; two chunks (`pd.concat`); a slice (a nonzero Arrow offset); a 2-row engine chunk
    (`PYTHSCRIBE_ENGINE_CHUNK_ROWS`, so the result spans chunks);
  * missing rows: none; some (rows 1 and the last); every row;
  * values: the edge strings (empty, ASCII, 2-, 3- and 4-byte characters, NUL, a combining mark, a leading U+FEFF, a
    40-byte row); a lone surrogate (only Python storages can hold one); one row longer than the decode block with a
    4-byte character across its end; empty rows only;
  * kernels: str -> str (`same_text`, `clean_phone`, `tag` with a constant), str -> str | None (`empty_none`,
    `always_none`), str | None -> str | None (`opt_text`), str -> bool (`luhn_ok`), str -> int | None (`n_or_none`);
  * entries: `Series.map(engine=wasm)`, the same with `na_action="ignore"`, `wasm(f)(Series)`, and
    `DataFrame.apply(axis=1, engine=wasm)` with row kernels (`row_text`, `row_join`, `row_empty_none`, `row_len`, `row_len_or_none`);
  * fallback: the default (CPython with a warning) and `fallback="raise"`.
Each cell: ["ok", dtype, pyarrow type, [(type, repr) per row], index, name, warnings, counters] or ["raise", type,
reason, row, message, warnings, counters], or ["construct", the constructor's exception] when the storage cannot hold
the values. `counters`: the direct entry's own (fallback reason, fallbacks, crossings, rows) of the call.

  PYTHONPATH=.:tests/pythscribe/data_engine python -c "import _gen_strbulk as G; G.dump('OUT.json')"
"""
from __future__ import annotations

import json
import os
import warnings

BLOCK = 1 << 14  # `_normalize.BULK_UTF8_BLOCK`, restated: the generator must not import what it tests

STORAGES = ("str", "string[pyarrow]", "string[python]", "str_python", "object")
CHUNKINGS = ("one", "concat", "sliced", "engine_chunks")
NULLS = ("none", "some", "all")
VALUES = {
    "edge": ["", "a", "é", "日本語", "𝔸", "a\x00b", "é", "﻿bom", "+1 (555) 123-4567", "4539148803436467",
             "x" * 40],
    "surrogate": ["ok", "\ud800", "b"],
    "block": ["a" * (BLOCK - 2) + "𝔸" + "tail", "é" * 9000, "ascii"],
    "empty": ["", "", ""],
}
SERIES_KERNELS = ("same_text", "clean_phone", "tag", "empty_none", "always_none", "opt_text", "luhn_ok", "n_or_none")
ROW_KERNELS = ("row_text", "row_join", "row_empty_none", "row_len", "row_len_or_none")
ENTRIES = ("series_map", "series_map_ignore", "udf_series")


def _dtype(name: str):
    import numpy as np
    import pandas as pd

    if name == "str_python":
        return pd.StringDtype("python", na_value=np.nan)
    return object if name == "object" else name


def _values(vname: str, nulls: str) -> list:
    vals = list(VALUES[vname])
    if nulls == "some":
        vals[1] = None
        vals[-1] = None
    elif nulls == "all":
        vals = [None] * len(vals)
    return vals


def _series(storage: str, vals: list, chunking: str, name: str = "v"):
    import pandas as pd

    dt = _dtype(storage)
    if chunking == "concat":
        h = len(vals) // 2
        s = pd.concat([pd.Series(vals[:h], dtype=dt), pd.Series(vals[h:], dtype=dt)], ignore_index=True)
    elif chunking == "sliced":
        s = pd.Series(["pad"] + vals, dtype=dt).iloc[1:]
    else:
        s = pd.Series(vals, dtype=dt)
    s.name = name
    return s


def _row(v) -> list:
    return [type(v).__name__, repr(v)]


def _observe(r) -> list:
    pa_type = None
    arr = getattr(r, "array", None)
    pa_arr = getattr(arr, "_pa_array", None)
    if pa_arr is not None:
        pa_type = str(pa_arr.type)
    return [str(r.dtype), pa_type, [_row(v) for v in r.tolist()], [repr(i) for i in r.index], repr(r.name)]


def _counters(u) -> list:
    if u is None:
        return []
    return [u.fallbacks, u.last_fallback_reason, u.batch_crossings, u.batch_rows]


def _outcome(call, u=None) -> list:
    c0 = _counters(u)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            r = call()
            out = ["ok"] + _observe(r)
        except Exception as e:  # noqa: BLE001 -- the refusal is the observable
            out = ["raise", type(e).__name__, getattr(e, "reason", None), getattr(e, "row", None), str(e)]
    c1 = _counters(u)  # this call's own counts (a `wasm(f)` object keeps its totals across calls)
    delta = [c1[1]] + [b - a for a, b in zip(c0[:1] + c0[2:], c1[:1] + c1[2:])] if u is not None else []
    return out + [[[x.category.__name__, str(x.message)] for x in w], delta]


def _with_chunks(chunking: str, call) -> list:
    if chunking != "engine_chunks":
        return call()
    old = os.environ.get("PYTHSCRIBE_ENGINE_CHUNK_ROWS")
    os.environ["PYTHSCRIBE_ENGINE_CHUNK_ROWS"] = "2"
    try:
        return call()
    finally:
        if old is None:
            os.environ.pop("PYTHSCRIBE_ENGINE_CHUNK_ROWS", None)
        else:
            os.environ["PYTHSCRIBE_ENGINE_CHUNK_ROWS"] = old


def _args(kname: str) -> dict:
    return {"t": "<"} if kname == "tag" else {}


def cells(storages=STORAGES, chunkings=CHUNKINGS, nulls_set=NULLS, values=tuple(VALUES)) -> dict:
    import pandas as pd

    import strbulk_kernels as K
    from pythscribe import wasm

    out = {}
    for st in storages:
        for ch in chunkings:
            for nl in nulls_set:
                for vn in values:
                    vals = _values(vn, nl)
                    try:
                        s = _series(st, vals, ch)
                        t = _series(st, list(reversed(vals)), ch, name="t")
                    except Exception as e:  # noqa: BLE001 -- e.g. pyarrow storage cannot hold a lone surrogate
                        out[f"{st}|{ch}|{nl}|{vn}"] = ["construct", type(e).__name__]
                        continue
                    for fb in ("default", "raise"):
                        for kn in SERIES_KERNELS:
                            f = getattr(K, kn)
                            kw = _args(kn)
                            for en in ENTRIES:
                                key = f"{st}|{ch}|{nl}|{vn}|{fb}|{en}|{kn}"
                                if en == "udf_series":
                                    u = wasm(f) if fb == "default" else wasm(f, fallback="raise")
                                    out[key] = _with_chunks(ch, lambda: _outcome(lambda: u(s, **kw), u))
                                    continue
                                eng = wasm if fb == "default" else wasm(fallback="raise")
                                na = "ignore" if en == "series_map_ignore" else None
                                out[key] = _with_chunks(ch, lambda: _outcome(
                                    lambda: s.map(f, na_action=na, engine=eng, **kw)))
                        df = pd.DataFrame({"s": s.reset_index(drop=True), "t": t.reset_index(drop=True)})
                        for kn in ROW_KERNELS:
                            g = getattr(K, kn)
                            u = wasm(g) if fb == "default" else wasm(g, fallback="raise")
                            out[f"{st}|{ch}|{nl}|{vn}|{fb}|apply_rows|{kn}"] = _with_chunks(
                                ch, lambda: _outcome(lambda: u(df), u))
                            eng = wasm if fb == "default" else wasm(fallback="raise")
                            out[f"{st}|{ch}|{nl}|{vn}|{fb}|frame_apply|{kn}"] = _with_chunks(
                                ch, lambda: _outcome(lambda: df.apply(g, axis=1, engine=eng)))
    return out


def dump(path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cells(), fh, ensure_ascii=True, indent=0, sort_keys=True)
