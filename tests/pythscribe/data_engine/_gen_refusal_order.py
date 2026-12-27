"""Generated refusal-order cells of the string entries: which refusal (or value) a call reports when its data, its
arguments, or both are bad, on the polars entry (`wasm(f)(pl.Series)`, `map_batches`), the pandas Series entries
(`Series.map(engine=wasm)`, `wasm(f)(pd.Series)`) and the frame entry (`wasm(g)(df)`).

The axes, crossed:
  * data: a valid column and every invalid-UTF-8 column of `_gen_polars_str.invalid_utf8_columns` (polars); a valid
    column and one holding a lone surrogate (pandas, which cannot hold invalid bytes);
  * chunking (polars): one chunk; the column followed by two valid chunks; two valid chunks followed by the column
    (`rechunk=False`), so a bad row sits in the first or the last chunk;
  * the i32 data cap (`_normalize.I32_MAX`, patched per cell): unpatched; the column's total over the cap while every
    chunk fits; a chunk over the cap; exactly at the total;
  * arguments: none; an unexpected keyword; a constant the kernel cannot bind (an extra positional, or a constant of
    a type that is not exactly int / float / str);
  * receivers: the exact type; a subclass that only inherits; a polars subclass whose `slice` substitutes values
    (upper-cased); a pandas subclass with its own `_constructor`.
Each cell: ["ok", values] or ["raise", exception type, reason, row, message].

  PYTHONPATH=.:tests/pythscribe/data_engine python -c "import _gen_refusal_order as G; G.dump('OUT.json')"
"""
from __future__ import annotations

import functools
import json


def _as(cls, s):
    """`s` re-classed as the polars subclass `cls` (the same column)."""
    o = cls.__new__(cls)
    o._s = s._s
    return o


def _polars_receivers():
    import polars as pl

    class Plain(pl.Series):
        pass

    class Up(pl.Series):
        def slice(self, offset, length=None):
            return super().slice(offset, length).str.to_uppercase()

    return {"exact": lambda s: s, "subclass": lambda s: _as(Plain, s), "subclass_slice": lambda s: _as(Up, s)}


def _pandas_receivers():
    import pandas as pd

    class P(pd.Series):
        @property
        def _constructor(self):
            return P

    return {"exact": lambda vals, dt: pd.Series(vals, dtype=dt), "subclass": lambda vals, dt: P(vals, dtype=dt)}


def _chunk_bytes(s) -> list:
    """Each chunk's data bytes (polars' byte lengths: an invalid row is never decoded)."""
    return [int(c.str.len_bytes().fill_null(0).sum()) for c in s.get_chunks()]


def _polars_data() -> dict:
    import polars as pl

    import _gen_polars_str as G

    out = {"valid": pl.Series("s", ["ok", None, "a row longer than twelve bytes", "é"], dtype=pl.String)}
    out.update({cid.split("/")[1]: s for cid, s in G.invalid_utf8_columns()})
    return out


def _chunkings(s) -> dict:
    import polars as pl

    tail = pl.Series("s", ["fine", "a second valid row, longer than twelve"], dtype=pl.String)
    return {"one": s, "then_chunks": pl.concat([s, tail, tail], rechunk=False),
            "after_chunks": pl.concat([tail, tail, s], rechunk=False)}


def _caps(total: int, chunks: list) -> dict:
    """cap name -> the patched I32_MAX (None: unpatched)."""
    out = {"none": None, "at_total": total}
    if total - 1 >= max(chunks):
        out["total_over"] = total - 1
    if max(chunks) > 0:
        out["chunk_over"] = max(chunks) - 1
    return out


def _outcome(call) -> list:
    try:
        r = call()
        if hasattr(r, "to_series"):
            r = r.to_series()
        return ["ok", list(r.to_list() if hasattr(r, "to_list") else r)]
    except Exception as e:  # noqa: BLE001 -- the refusal is the observable
        return ["raise", type(e).__name__, getattr(e, "reason", None), getattr(e, "row", None), str(e)]


def _with_cap(cap, call) -> list:
    from pythscribe.data import _normalize as N

    old = N.I32_MAX
    if cap is not None:
        N.I32_MAX = cap
    try:
        return _outcome(call)
    finally:
        N.I32_MAX = old


# args name -> (kernel, positional, keyword); "none" binds, the others are refused for the arguments alone
POLARS_ARGS = {("same_text", "none"): ((), {}), ("same_text", "bogus_kw"): ((), {"bogus": 1}),
               ("same_text", "extra_positional"): (("x",), {}),
               ("tagged", "none"): (("<",), {}), ("tagged", "bogus_kw"): (("<",), {"bogus": 1}),
               ("tagged", "bad_const"): (([1],), {})}


def cells() -> dict:
    import pandas as pd
    import polars as pl

    import str_entry_kernels as K
    from pythscribe import wasm

    out = {}
    recv = _polars_receivers()
    for dname, base in _polars_data().items():
        for chname, s0 in _chunkings(base).items():
            chunks = _chunk_bytes(s0)
            for cname, cap in _caps(sum(chunks), chunks).items():
                for rname, mk in recv.items():
                    s = mk(s0)
                    for (kname, aname), (a, kw) in POLARS_ARGS.items():
                        u = wasm(getattr(K, kname), fallback="raise")
                        key = f"polars_direct|{dname}|{chname}|{cname}|{kname}:{aname}|{rname}"
                        out[key] = _with_cap(cap, lambda: u(s, *a, **kw))
                    if rname != "exact":
                        continue  # `map_batches` hands the function polars' own Series whatever the column was
                    for aname, kw in (("none", {}), ("bogus_kw", {"bogus": 1})):
                        u = wasm(K.same_text, fallback="raise")
                        f = functools.partial(u, **kw) if kw else u
                        key = f"polars_map_batches|{dname}|{chname}|{cname}|same_text:{aname}|{rname}"
                        out[key] = _with_cap(cap, lambda: s0.alias("s").to_frame().select(
                            pl.col("s").map_batches(f, return_dtype=pl.String)))
    precv = _pandas_receivers()
    pdata = {"valid": (["ok", "a row longer than twelve bytes"], "str"), "surrogate": (["ok", "\ud800"], object)}
    for dname, (vals, dt) in pdata.items():
        total = sum(len(v.encode("utf-8", "surrogatepass")) for v in vals)
        for cname, cap in (("none", None), ("total_over", total - 1)):
            for rname, mk in precv.items():
                ps = mk(vals, dt)
                for aname, (a, kw) in (("none", ((), {})), ("bogus_kw", ((), {"bogus": 1})),
                                       ("extra_positional", (("x",), {}))):
                    u = wasm(K.same_text, fallback="raise")
                    out[f"pandas_udf_series|{dname}|one|{cname}|same_text:{aname}|{rname}"] = \
                        _with_cap(cap, lambda: u(ps, *a, **kw))
                    if not a:  # (`Series.map` forwards keywords only)
                        out[f"pandas_series_map|{dname}|one|{cname}|same_text:{aname}|{rname}"] = \
                            _with_cap(cap, lambda: ps.map(K.same_text, engine=wasm(fallback="raise"), **kw))
                    df = pd.DataFrame({"s": ps})
                    r = wasm(K.row_len, fallback="raise")
                    out[f"pandas_apply_rows|{dname}|one|{cname}|row_len:{aname}|{rname}"] = \
                        _with_cap(cap, lambda: r(df, *a, **kw))
    return out


def dump(path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cells(), fh, ensure_ascii=True, indent=0, sort_keys=True)
