"""The writer's nested round-trip generator: float width x payload class x container shape x library x null
position x array offset, every case built from RAW BITS through Arrow (or numpy scalars), judged on raw bits.

Axes (derived from the IEEE-754 layout of each width and from the container kinds the writer's readers dispatch
on, `d1_canon._arrow_array` / `enc` / `np_values`):
- width: binary16, binary32, binary64 (`_FMT`: sign / exponent / quiet-bit positions);
- payload class: signalling NaN (lowest and highest payload), quiet NaN (default and with payload), each with
  either sign, +-0, +-inf, the smallest and largest subnormal, +-1;
- shape: top / list / list<list> / fixed-size list / struct / list<struct> / struct<list>, each as a polars
  Series (via `pl.from_arrow`) AND as a pandas Arrow-backed Series (the Arrow array as built, offsets kept); a
  polars frame of a List column; a pandas object Series of Python lists of numpy scalars;
  Python list / tuple / dict nesting of numpy scalars; a numpy array;
- null: none, a null leaf next to the value, a null container slot next to it;
- offset: 0, or the outermost array sliced by one (a non-zero Arrow offset at the top and at the leaf).

Each case is judged by `check_case`:
1. the constructed object holds the intended bits (`stored_bits`, an independent reader: polars compute /
   `to_numpy` bytes, numpy scalar `.view`), else the case is "unconstructible" (reported, never silently passed);
2. the round trip (`d1_values.roundtrip`: observe -> dump -> json -> rebuild -> judge -> re-observe) holds;
3. the rebuilt object holds the SAME raw bits;
4. the PAIRED partner (the same case with the pattern's quiet bit, or its sign bit, flipped) observes to different
   bytes, and the judge says it differs.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import polars as pl
import pyarrow as pa

import d1_canon as C
import d1_values as V

# width -> (arrow type, uint dtype, float dtype, sign bit, exponent mask, quiet bit)
_FMT = {
    16: (pa.float16(), np.uint16, np.float16, 0x8000, 0x7C00, 0x0200),
    32: (pa.float32(), np.uint32, np.float32, 0x80000000, 0x7F800000, 0x00400000),
    64: (pa.float64(), np.uint64, np.float64, 0x8000000000000000, 0x7FF0000000000000, 0x0008000000000000),
}
ONE = {16: 0x3C00, 32: 0x3F800000, 64: 0x3FF0000000000000}


def payloads(w: int) -> dict[str, int]:
    _, _, _, sign, exp, quiet = _FMT[w]
    out = {"snan_min": exp | 1, "snan_max": exp | (quiet - 1), "qnan": exp | quiet, "qnan_payload": exp | quiet | 1,
           "zero": 0, "inf": exp, "subnormal_min": 1, "subnormal_max": quiet * 2 - 1, "one": ONE[w]}
    out.update({"neg_" + k: v | sign for k, v in list(out.items())})
    return out


def partners(w: int, bits: int) -> dict[str, int]:
    """The patterns one canonicalising step away: the quiet bit set / cleared (NaNs), the sign flipped (all)."""
    _, _, _, sign, exp, quiet = _FMT[w]
    out = {"sign": bits ^ sign}
    if bits & exp == exp and bits & (exp | (quiet * 2 - 1)) != exp:  # a NaN
        flipped = bits ^ quiet
        if flipped & (quiet * 2 - 1) & ~exp:  # still a NaN (a signalling NaN needs a non-zero payload)
            out["quiet"] = flipped
    return out


def _leaf(w: int, bits: list[int], null_at: int | None, offset: int):
    """A float Arrow array from raw bits (`from_buffers`: no float conversion anywhere), with a null slot at
    `null_at` and `offset` leading slots sliced away."""
    t, ut, _, _, _, _ = _FMT[w]
    full = [ONE[w]] * offset + bits
    valid = np.ones(len(full), dtype=bool)
    if null_at is not None:
        valid[offset + null_at] = False
    vbuf = pa.array(valid, type=pa.bool_()).buffers()[1] if not valid.all() else None
    arr = pa.Array.from_buffers(t, len(full), [vbuf, pa.py_buffer(np.array(full, dtype=ut).tobytes())],
                                null_count=int((~valid).sum()))
    return arr.slice(offset)


def _list(child, groups: list[int | None], large=True, offset=0):
    """A list array over `child` with the given group sizes (None = a null list slot), `offset` NON-EMPTY slots in
    front sliced away: the result has a non-zero Arrow offset AND its first list offset is non-zero (the sliced
    slots hold child elements, so a reader that indexes the child from 0 reads the wrong elements)."""
    if offset and len(child) >= 1:
        child = pa.concat_arrays([child.slice(0, 1)] * offset + [child])
        sizes = [1] * offset + groups
    else:
        sizes = [0] * offset + groups
    offs, mask = [0], []
    for g in sizes:
        offs.append(offs[-1] + (g or 0))
        mask.append(g is None)
    cls, ot = (pa.LargeListArray, pa.int64()) if large else (pa.ListArray, pa.int32())
    return cls.from_arrays(pa.array(offs, type=ot), child, mask=pa.array(mask, type=pa.bool_())).slice(offset)


def _struct(child, null_at: int | None, name="x"):
    mask = [i == null_at for i in range(len(child))]
    return pa.StructArray.from_arrays([child], fields=[pa.field(name, child.type)],
                                      mask=pa.array(mask, type=pa.bool_()))


def _np_scalars(w: int, bits: list[int]):
    _, ut, ft, _, _, _ = _FMT[w]
    return list(np.array(bits, dtype=ut).view(ft))


# shape -> builder(w, bits, null, offset) -> object; `bits` is the leaf list (the value under test + a filler)
def _shapes():
    # Arrow-level builders: the polars shapes convert them with `pl.from_arrow` (which may rechunk away an
    # offset), the pandas Arrow shapes wrap them as they are (the offset reaches the writer's reader)
    def a_top(w, b, null, off):
        return _leaf(w, b + ([0] if null else []), len(b) if null else None, off)

    def a_list(w, b, null, off):
        leaf = _leaf(w, b + ([0] if null == "leaf" else []), len(b) if null == "leaf" else None, off)
        groups = [len(leaf)] + ([None] if null == "container" else [])
        return _list(leaf, groups, offset=off)

    def a_list_list(w, b, null, off):
        leaf = _leaf(w, b + ([0] if null == "leaf" else []), len(b) if null == "leaf" else None, off)
        inner = _list(leaf, [len(leaf) - 1, 1, 0] + ([None] if null == "container" else []), offset=off)
        return _list(inner, [len(inner)], offset=off)

    def a_array(w, b, null, off):
        leaf = _leaf(w, b + ([0] if null == "leaf" else []), len(b) if null == "leaf" else None, 0)
        n = len(leaf)
        rows = [_leaf(w, [ONE[w]] * n, None, 0)] * off + [leaf] + (
            [_leaf(w, [ONE[w]] * n, None, 0)] if null == "container" else [])
        mask = [False] * off + [False] + ([True] if null == "container" else [])
        return pa.FixedSizeListArray.from_arrays(pa.concat_arrays(rows), n,
                                                 mask=pa.array(mask, type=pa.bool_())).slice(off)

    def a_struct(w, b, null, off):
        leaf = _leaf(w, [ONE[w]] * off + b + [ONE[w]], off + len(b) if null == "leaf" else None, 0)
        return _struct(leaf, off + len(b) if null == "container" else None).slice(off)

    def a_list_struct(w, b, null, off):
        leaf = _leaf(w, b + [ONE[w]], len(b) if null == "leaf" else None, off)
        st = _struct(leaf, len(b) if null == "container" else None)
        return _list(st, [len(st)], offset=off)

    def a_struct_list(w, b, null, off):
        leaf = _leaf(w, b + ([0] if null == "leaf" else []), len(b) if null == "leaf" else None, off)
        lst = _list(leaf, [0] * off + [len(leaf)] + ([None] if null == "container" else []))
        return _struct(lst, None, name="l").slice(off)

    arrow = {"top": a_top, "list": a_list, "list.list": a_list_list, "array": a_array, "struct": a_struct,
             "list.struct": a_list_struct, "struct.list": a_struct_list}

    def pl_of(a):
        # `take` materialises the slice: polars' import refuses a sliced fixed-size list with a validity mask
        # (an import limit, not a value: the pandas shapes keep the offset for the reader)
        def f(w, b, null, off):
            arr = a(w, b, null, off)
            return pl.from_arrow(arr.take(pa.array(range(len(arr)), type=pa.int64())) if off else arr)
        return f

    def pd_of(a):
        return lambda w, b, null, off: pd.Series(pd.arrays.ArrowExtensionArray(a(w, b, null, off)))

    def pl_frame(w, b, null, off):
        c = pl.from_arrow(a_list(w, b, null, off)).alias("c")
        return pl.DataFrame([c, pl.Series("k", [1] * len(c))])

    def pd_object(w, b, null, off):
        sc = _np_scalars(w, b)
        out = pd.Series([None] * (2 if null else 1), dtype=object)
        out.iloc[0] = sc + ([None] if null == "leaf" else [])
        return out

    def py_list(w, b, null, off):
        sc = _np_scalars(w, b)
        return sc + ([None] if null else [])

    def py_nested(w, b, null, off):
        sc = _np_scalars(w, b)
        return [(sc[0],), {"k": sc + ([None] if null == "leaf" else [])}, None if null == "container" else [sc]]

    def np_array(w, b, null, off):
        _, ut, ft, _, _, _ = _FMT[w]
        return np.array([ONE[w]] * off + b, dtype=ut).view(ft)[off:]

    out = {f"pl.{k}": pl_of(a) for k, a in arrow.items()}
    out.update({f"pd.arrow.{k}": pd_of(a) for k, a in arrow.items()})
    out.update({"pl.frame": pl_frame, "pd.object.list": pd_object, "py.list": py_list, "py.nested": py_nested,
                "np.array": np_array})
    return out


SHAPES = _shapes()
NULLS = ("none", "leaf", "container")
OFFSETS = (0, 1)
_NO_NULL_AXIS = {"np.array"}
_NO_OFFSET_AXIS = {"pd.object.list", "py.list", "py.nested"}


def cases(widths=(16, 32, 64)):
    """[(label, width, pattern, builder)] over the full cross product (axes a shape does not have are skipped)."""
    out = []
    for w in widths:
        for pname, bits in payloads(w).items():
            for shape, build in SHAPES.items():
                for null in (("none",) if shape in _NO_NULL_AXIS else NULLS):
                    for off in ((0,) if shape in _NO_OFFSET_AXIS else OFFSETS):
                        out.append((f"f{w}|{pname}|{shape}|null={null}|off={off}", w, bits,
                                    lambda b, build=build, w=w, null=null, off=off: build(w, [b, ONE[w]], null, off)))
    return out


# ------------------------------------------------------------------------------------------- the bits judge
def stored_bits(v, w: int) -> list[int]:
    """Every non-null float leaf's raw bits, in order, read WITHOUT the writer (polars compute + `to_numpy`
    bytes for Arrow-backed data, `.view` for numpy scalars)."""
    _, ut, ft, _, _, _ = _FMT[w]
    t = type(v)
    if t is pl.DataFrame:
        return [b for c in v.get_columns() if c.dtype != pl.Int64 for b in stored_bits(c, w)]
    if t is pl.Series:
        name = type(v.dtype).__name__
        s = v.drop_nulls()
        if name.startswith("Float"):
            x = s.to_numpy()
            assert x.dtype == np.dtype(ft), (x.dtype, ft)
            return x.view(ut).tolist()
        if name == "List":
            return stored_bits(s.explode(empty_as_null=False), w)
        if name == "Array":
            return stored_bits(s.arr.explode(), w)
        if name == "Struct":
            return [b for f in s.dtype.fields for b in stored_bits(s.struct.field(f.name), w)]
        raise TypeError(name)
    if t is pd.Series:
        if type(v.array) is pd.arrays.ArrowExtensionArray:
            return stored_bits(pl.from_arrow(v.array.__arrow_array__().combine_chunks()), w)
        return [b for x in v.tolist() if x is not None for b in stored_bits(x, w)]
    if t is np.ndarray:
        return np.ascontiguousarray(v).view(ut).tolist()
    if t in (list, tuple):
        return [b for x in v for b in stored_bits(x, w)]
    if t is dict:
        return [b for x in v.values() for b in stored_bits(x, w)]
    if v is None:
        return []
    if t is ft:
        return [int(np.array(v).view(ut))]
    raise TypeError(t)


def check_case(label: str, w: int, bits: int, build) -> list[str]:
    """[] when the case and every partner pass; otherwise the failures (prefixed by kind)."""
    v = build(bits)
    want = stored_bits(build(bits), w)
    if bits not in want:
        return [f"unconstructible: {label}: stored {['%x' % b for b in want]}"]
    fails = []
    try:
        ok, why = V.roundtrip(v)
        if not ok:
            fails.append(f"roundtrip: {label}: {why[:160]}")
        else:
            back = C.rebuild(json.loads(C.dump(C.observe(v))))
            got = stored_bits(back, w)
            if got != want:
                fails.append(f"bits: {label}: {['%x' % b for b in want]} -> {['%x' % b for b in got]}")
    except Exception as e:  # a rebuild that cannot run is a failed round trip; the pairs are still judged
        fails.append(f"roundtrip: {label}: {type(e).__name__}: {e}"[:200])
    line = C.dump(C.observe(v))
    for pk, pb in partners(w, bits).items():
        p = build(pb)
        if pb not in stored_bits(p, w):
            fails.append(f"unconstructible: {label} partner {pk}")
            continue
        if C.dump(C.observe(p)) == line:
            fails.append(f"collision: {label} vs partner {pk} ({bits:x} / {pb:x})")
        if V.exact_same(v, p):
            fails.append(f"judge-blind: {label} vs partner {pk} ({bits:x} / {pb:x})")
    return fails


def run(widths=(16, 32, 64)) -> dict:
    """Every case; returns counts and the first failures. `lossy` = cases with a roundtrip / bits / collision
    failure; `judge_blind` = partner pairs the judge called the same; `unconstructible` = cases whose input could
    not hold its own bits (reported: a vacuous case is never counted as a pass)."""
    allc = cases(widths)
    out = {"cases": len(allc), "pairs": 0, "lossy": 0, "judge_blind": 0, "unconstructible": 0, "errors": 0,
           "failures": []}
    for label, w, bits, build in allc:
        out["pairs"] += len(partners(w, bits))
        try:
            fails = check_case(label, w, bits, build)
        except Exception as e:  # a case that cannot even run is a failure, never a pass
            fails = [f"error: {label}: {type(e).__name__}: {e}"[:240]]
        kinds = {f.split(":", 1)[0] for f in fails}
        out["lossy"] += bool(kinds & {"roundtrip", "bits", "collision"})
        out["judge_blind"] += "judge-blind" in kinds
        out["unconstructible"] += "unconstructible" in kinds
        out["errors"] += "error" in kinds
        out["failures"] += fails[:2] if len(out["failures"]) < 40 else []
    return out
