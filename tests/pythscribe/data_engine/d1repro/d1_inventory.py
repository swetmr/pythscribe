"""The dtype inventory of the installed libraries, by introspection, with a sample object per dtype.

Nothing here decides what the writer admits (d1_canon admits by self-check): the inventory is what the libraries
HAVE, so that a dtype the writer mishandles is found whether or not anyone thought of it.

- numpy: every scalar type in `np.sctypeDict`, every datetime / timedelta unit, sized strings / bytes / void,
  non-native byte order, plus the dtypes that are deliberately NOT representable (structured, user metadata,
  extended precision; a sub-array dtype is the dtype of no array: numpy dissolves it into the array's shape);
- Arrow: every type pyarrow's zero-argument factories create, the parametric factories over their parameters (units, time zones,
  precision / scale / width), and every leaf under each NESTING (`ARROW_NESTINGS`: list / large list / fixed-size
  list with every child-field parameter, struct, map, dictionary, two levels; and the layouts the grammar has no
  rule for: list views, unions, run-end encoding);
- pandas: every `ExtensionDtype` class in pandas' class tree, instantiated over its parameters; every Arrow type
  as an `ArrowDtype`; every numpy dtype pandas keeps;
- polars: every `DataType` class in polars' class tree that a Series can hold, the parametric ones over their
  parameters and over every other dtype as their inner type.

`cases()` -> [(label, library, build)], `build(variant)` returning a fresh object of that dtype; variants 0 and 1
hold different values (the injectivity sweep pairs them). Arrow samples are generated FROM THE LAYOUT of the type
(`random_array`: random bytes of the leaf's own width, random validity, sizes and nesting), so every admitted
format gets values without a per-type sample table. `run()` round-trips every case and classifies it as exact,
unobservable (fail closed, with its reason) or failed.
"""
from __future__ import annotations

import datetime as dt
import decimal
import random
import zoneinfo

import numpy as np
import pandas as pd
import polars as pl
import pyarrow as pa

import d1_canon as C
import d1_cdata as X
import d1_schema as S
import d1_values as V


def _subclasses(c: type) -> list[type]:
    out = []
    for s in c.__subclasses__():
        out.append(s)
        out += _subclasses(s)
    return out


# ------------------------------------------------------------------------------------------- Arrow
def random_array(field: dict, n: int, rng: random.Random) -> dict:
    """A random `arrow.array` node of `field`, generated from its layout alone."""
    fmt = S.untext(field["format"])
    kind, w = S.layout(fmt)
    nullable = bool(field["flags"] & 2)
    valid = [False] * n if kind == "null" else [not (nullable and rng.random() < 0.3) for _ in range(n)]
    nv = valid.count(True)
    data: list = []
    children: list = []
    dictionary = S.make("py.none")
    if field["dictionary"]["k"] != "py.none":
        dictionary = random_array(field["dictionary"], 3, rng)
        data = [rng.randrange(3).to_bytes(w, "little").hex() for _ in range(nv)]
    elif kind == "fixed":
        if fmt.startswith("d:"):  # a decimal's value fits its precision
            p = int(fmt[2:].split(",")[0])
            data = [rng.randrange(-10 ** p + 1, 10 ** p).to_bytes(w, "little", signed=True).hex() for _ in range(nv)]
        elif fmt == "tdm":  # a date in milliseconds is a whole number of days
            data = [(rng.randrange(-10 ** 4, 10 ** 4) * 86400000).to_bytes(w, "little", signed=True).hex() for _ in range(nv)]
        elif fmt.startswith("tt"):  # a time of day lies inside the day
            data = [rng.randrange(80000).to_bytes(w, "little").hex() for _ in range(nv)]
        else:
            data = [rng.randbytes(w).hex() for _ in range(nv)]
    elif kind == "bool":
        data = [rng.random() < 0.5 for _ in range(nv)]
    elif kind in ("varbin", "view"):
        text = fmt in ("u", "U", "vu")
        for _ in range(nv):
            ln = rng.choice((0, 1, 5, 12, 13, 30))
            b = bytes(rng.choice(b"abcxyz 09") for _ in range(ln)) if text else rng.randbytes(ln)
            data.append(S.hexlp(b))
    elif kind == "list":
        data = [rng.choice((0, 1, 2, 3)) for _ in range(nv)]
        children = [random_array(field["children"][0], sum(data), rng)]
    elif kind == "fsl":
        children = [random_array(field["children"][0], w * nv, rng)]
    elif kind == "struct":
        children = [random_array(c, nv, rng) for c in field["children"]]
    return S.make("arrow.array", n=n, valid="".join("1" if x else "0" for x in valid), data=data,
                  children=children, dictionary=dictionary)


def arrow_sample(t: pa.DataType, variant: int = 0, n: int = 5):
    """A pyarrow array of type `t` (imported by pyarrow from layout-generated buffers); raises
    `d1_schema.Unsupported` for a type the grammar has no layout for."""
    field = X.read_schema(t)
    rng = random.Random(f"{t}|{variant}")
    arr = pa.array(X.build(field, random_array(field, n, rng)))
    if not arr.type.equals(t, check_metadata=True):
        raise AssertionError(f"sample of {t} came out as {arr.type}")
    arr.validate(full=True)
    return arr


def arrow_leaves() -> list:
    out: dict = {}
    for name in sorted(dir(pa)):  # pyarrow's own type factories that take no argument ("Create instance of ...")
        f = getattr(pa, name)
        if name.startswith("_") or isinstance(f, type) or not callable(f) or "Create" not in (f.__doc__ or "")[:60]:
            continue
        try:
            t = f()
        except Exception:
            continue  # a parametric factory: covered by the parameter grid below
        if isinstance(t, pa.DataType):
            out[str(t)] = t
    params = [pa.timestamp(u, tz) for u in ("s", "ms", "us", "ns") for tz in (None, "UTC", "Europe/Paris", "+05:30")]
    params += [pa.duration(u) for u in ("s", "ms", "us", "ns")]
    params += [pa.time32("s"), pa.time32("ms"), pa.time64("us"), pa.time64("ns"), pa.date32(), pa.date64()]
    params += [pa.decimal32(5, 2), pa.decimal64(10, 3), pa.decimal128(20, 4), pa.decimal128(38, 0),
               pa.decimal128(10, -2), pa.decimal256(50, 5), pa.binary(1), pa.binary(7)]
    params += [pa.month_day_nano_interval(), pa.string_view(), pa.binary_view(), pa.float16(), pa.null(), pa.bool_()]
    for t in params:
        out[str(t)] = t
    return [out[k] for k in sorted(out)]


def _f(name, t, nullable=True, metadata=None):
    return pa.field(name, t, nullable=nullable, metadata=metadata)


# nesting name -> the type that puts leaf `t` there (the child-field parameters are axes of their own)
ARROW_NESTINGS = {
    "list": lambda t: pa.list_(t),
    "list.item_not_null": lambda t: pa.list_(_f("item", t, False)),
    "list.item_named": lambda t: pa.list_(_f("x", t)),
    "list.item_metadata": lambda t: pa.list_(_f("item", t, metadata={b"k": b"v"})),
    "large_list": lambda t: pa.large_list(t),
    "fsl2": lambda t: pa.list_(t, 2),
    "fsl1": lambda t: pa.list_(t, 1),
    "fsl1.item_not_null": lambda t: pa.list_(_f("item", t, False), 1),
    "fsl1.item_named": lambda t: pa.list_(_f("x", t), 1),
    "struct": lambda t: pa.struct([("a", t), ("b", pa.int8())]),
    "struct.reordered": lambda t: pa.struct([("b", pa.int8()), ("a", t)]),
    "struct.field_not_null": lambda t: pa.struct([_f("a", t, False), _f("b", pa.int8())]),
    "struct.field_metadata": lambda t: pa.struct([_f("a", t, metadata={b"k": b"v"}), _f("b", pa.int8())]),
    "map": lambda t: pa.map_(pa.string(), t),
    "map.keys_sorted": lambda t: pa.map_(pa.string(), t, keys_sorted=True),
    "dictionary": lambda t: pa.dictionary(pa.int8(), t),
    "dictionary.ordered": lambda t: pa.dictionary(pa.int8(), t, ordered=True),
    "dictionary.int32": lambda t: pa.dictionary(pa.int32(), t),
    "list.list": lambda t: pa.list_(pa.list_(t)),
    "list.struct": lambda t: pa.list_(pa.struct([("a", t)])),
    "struct.list": lambda t: pa.struct([("l", pa.list_(t))]),
    "list.fsl2": lambda t: pa.list_(pa.list_(t, 2)),
    # layouts the grammar has no rule for (must come out unobservable, never as a lossy read)
    "list_view": lambda t: pa.list_view(t),
    "large_list_view": lambda t: pa.large_list_view(t),
    "dense_union": lambda t: pa.dense_union([_f("a", t), _f("b", pa.int8())]),
    "sparse_union": lambda t: pa.sparse_union([_f("a", t), _f("b", pa.int8())]),
    "run_end_encoded": lambda t: pa.run_end_encoded(pa.int32(), t),
}


def arrow_types() -> list[tuple[str, pa.DataType]]:
    """[(label, type)]: every leaf, and every leaf under every nesting pyarrow accepts it in."""
    out = [(f"{t}", t) for t in arrow_leaves()]
    for name, wrap in ARROW_NESTINGS.items():
        for t in arrow_leaves():
            try:
                out.append((f"{name}<{t}>", wrap(t)))
            except (pa.ArrowException, TypeError, ValueError):
                continue  # pyarrow has no such type (a dictionary of a nested type, a run-end type of nulls, ...)
    return out


def _arrow_builder(t):
    def build(variant: int = 0):
        try:
            return arrow_sample(t, variant)
        except (S.Unsupported, pa.ArrowException):
            return pa.nulls(3, t)  # no layout rule (or pyarrow cannot validate the sample): an all-null array
    return build


# ------------------------------------------------------------------------------------------- numpy
NP_UNITS = ("Y", "M", "W", "D", "h", "m", "s", "ms", "us", "ns", "ps", "fs", "as")


def numpy_dtypes() -> list[np.dtype]:
    out: dict = {}

    def add(d):
        d = np.dtype(d)
        out[(d.str, d.char, type(d).__name__, repr(d.metadata), repr(d.fields), repr(d.subdtype), d.isalignedstruct)] = d
    for t in np.sctypeDict.values():
        if np.dtype(t).itemsize:  # (`str` / `bytes` / `void` without a size are not the dtype of any array)
            add(t)
    for code in ("M8", "m8"):
        add(code)
        for u in NP_UNITS:
            add(f"{code}[{u}]")
        add(f"{code}[10ms]")
    for s in ("S5", "S1", "U3", "U1", "V4", ">f8", ">f4", ">i2", ">u8", ">U2", ">M8[ns]", ">c16", "O"):
        add(s)
    # deliberately not representable: fail closed
    add([("a", "f4"), ("b", "i8")])
    add(np.dtype([("a", "f4"), ("b", "i1")], align=True))
    add(np.dtype("f8", metadata={"k": 1}))
    return [out[k] for k in sorted(out, key=repr)]


def np_sample(d: np.dtype, variant: int = 0, n: int = 3) -> np.ndarray:
    if d.kind == "O":
        return np.array([1, "a", None, 2.5 + variant], dtype=object)[:n + 1]
    if d.hasobject:
        return np.zeros(n, dtype=d)
    if d.kind == "U":  # (not every 4 bytes are a code point)
        return np.array([("a\u00df\U0001d518" * d.itemsize)[i + variant:][:d.itemsize // 4] for i in range(n)]).astype(d)
    raw = bytes((i * 37 + 11 + 101 * variant) & 0xFF for i in range(n * d.itemsize))
    return np.frombuffer(raw, dtype=d, count=n).copy()


# ------------------------------------------------------------------------------------------- pandas
PD_TZS = ("UTC", zoneinfo.ZoneInfo("Europe/Paris"), dt.timezone(dt.timedelta(hours=-5, minutes=-30), "X"))


def pandas_cases() -> tuple[list, list]:
    """([(label, build)], uncovered concrete classes): every pandas ExtensionDtype class, over its parameters."""
    out: list = []
    seen: set = set()

    def add(label, dtype_cls, build):
        seen.add(dtype_cls)
        out.append((label, build))
    classes = [c for c in _subclasses(pd.api.extensions.ExtensionDtype)
               if c.__module__ == "pandas" or c.__module__.startswith("pandas.")]
    masked = pd.core.arrays.masked.BaseMaskedArray
    for c in classes:
        try:
            arr_cls = c().construct_array_type() if not c._metadata else None
        except Exception:
            arr_cls = None
        if arr_cls is not None and issubclass(arr_cls, masked):
            def build(variant=0, c=c, arr_cls=arr_cls):
                vals = np_sample(c().numpy_dtype, variant, 4)
                if vals.dtype.kind == "b":
                    vals = np.array([True, False, True, bool(variant)])
                return pd.Series(arr_cls(vals, np.array([False, True, False, False])))
            try:
                build()
            except Exception:
                continue  # an abstract family base (IntegerDtype, FloatingDtype): no array has it
            add(f"masked:{c.__name__}", c, build)
    for storage in ("python", "pyarrow"):
        for na in (pd.NA, np.nan):
            add(f"StringDtype({storage},{na})", pd.StringDtype,
                lambda variant=0, storage=storage, na=na: pd.Series(
                    ["a", None, "\U0001d518" if storage == "pyarrow" else "\ud800", "v%d" % variant],
                    dtype=pd.StringDtype(storage, na_value=na)))
    for cats in (["a", "b"], ["b", "a"], ["a", "b", "z"], [1, 2], [1.5, -0.0], [pd.Timestamp("2024-01-01")], []):
        for ordered in (False, True):
            add(f"CategoricalDtype({cats},{ordered})", pd.CategoricalDtype,
                lambda variant=0, cats=cats, ordered=ordered: pd.Series(pd.Categorical.from_codes(
                    [min(variant, len(cats) - 1), -1, len(cats) - 1] if cats else [-1, -1],
                    dtype=pd.CategoricalDtype(cats, ordered=ordered))))
    for unit in ("s", "ms", "us", "ns"):
        for tz in PD_TZS:
            add(f"DatetimeTZDtype({unit},{tz})", pd.DatetimeTZDtype,
                lambda variant=0, unit=unit, tz=tz: pd.Series(
                    pd.DatetimeIndex(np.array([1700000000 + variant, -1, np.iinfo(np.int64).min], dtype="M8[s]"))
                    .as_unit(unit).tz_localize("UTC").tz_convert(tz)))
    add("PeriodDtype(D)", pd.PeriodDtype, lambda variant=0: pd.Series(pd.period_range("2024", periods=2 + variant)))
    add("IntervalDtype(int64,right)", pd.IntervalDtype, lambda variant=0: pd.Series(pd.interval_range(0, 2 + variant)))
    add("SparseDtype(float64)", pd.SparseDtype, lambda variant=0: pd.Series(pd.arrays.SparseArray([1.0, 0.0, variant])))
    for label, t in arrow_types():
        add(f"ArrowDtype({label})", pd.ArrowDtype,
            lambda variant=0, t=t: pd.Series(pd.arrays.ArrowExtensionArray(_arrow_builder(t)(variant))))
    for d in numpy_dtypes():
        try:
            kept = pd.Series(np_sample(d)).dtype == d
        except Exception:
            kept = False
        if kept:  # a numpy dtype pandas stores as it is (a NumpyEADtype array)
            add(f"numpy-backed:{d.str}({d.char}){'+meta' if d.metadata else ''}", type(pd.Series(np_sample(d)).array.dtype),
                lambda variant=0, d=d: pd.Series(np_sample(d, variant)))
    uncovered = [c.__name__ for c in classes if c not in seen and not any(issubclass(s, c) and s is not c for s in seen)]
    return out, sorted(uncovered)


# ------------------------------------------------------------------------------------------- polars
_PL_RANGE = {"Int8": 7, "Int16": 15, "Int32": 31, "Int64": 63, "Int128": 127}


def pl_values(d, variant: int = 0, nested: bool = False) -> list:
    """Three Python values a Series of polars dtype `d` holds (a null in the middle), by the dtype's structure."""
    if isinstance(d, type):
        d = d()
    name = type(d).__name__
    if name in _PL_RANGE:
        return [variant - 1, None, -(2 ** _PL_RANGE[name])]
    if name.startswith("UInt"):
        # (polars builds a NESTED UInt128 from Python ints through Int128: its top bit only at the top level)
        return [variant, None, 2 ** (int(name[4:]) - (1 if nested and name == "UInt128" else 0)) - 1]
    if name.startswith("Float"):
        return [1.5 + variant, None, -0.0]
    if name == "Boolean":
        return [bool(variant), None, True]
    if name == "String":
        return ["a%d" % variant, None, "a much longer string than twelve bytes ß"]
    if name == "Binary":
        return [bytes([variant]), None, b"\x00\xff" * 9]
    if name == "Date":
        return [dt.date(2024, 1, 1 + variant), None, dt.date(1, 1, 1)]
    if name == "Time":
        return [dt.time(1, 2, 3, variant), None, dt.time(23, 59, 59, 999999)]
    if name == "Datetime":
        return [dt.datetime(2024, 1, 1, 0, 0, variant), None, dt.datetime(1970, 1, 1)]
    if name == "Duration":
        return [dt.timedelta(seconds=variant, milliseconds=5), None, dt.timedelta(days=-1)]
    if name == "Decimal":
        return [decimal.Decimal(variant).scaleb(-d.scale), None, decimal.Decimal(-1).scaleb(-d.scale)]
    if name == "Null":
        return [None, None, None]
    if name == "Object":
        return [{"k": variant}, None, (1, "x")]
    if name == "Enum":
        cats = d.categories.to_list()
        return [cats[variant % len(cats)], None, cats[-1]]
    if name == "Categorical":
        return ["c%d" % variant, None, "b"]
    if name == "List":
        a, _, c = pl_values(d.inner, variant, True)
        return [[a, None, c], None, []]
    if name == "Array":
        a, _, c = pl_values(d.inner, variant, True)
        return [[a if i % 2 == 0 else c for i in range(d.size)], None, [c] * d.size]
    if name == "Struct":
        cols = [pl_values(f.dtype, variant, True) for f in d.fields]
        return [{f.name: col[0] for f, col in zip(d.fields, cols)}, None,
                {f.name: col[2] for f, col in zip(d.fields, cols)}]
    raise TypeError(f"no sample for polars {name}")


def polars_dtypes() -> tuple[list, list]:
    """([dtype instance], class names a Series cannot hold): polars' DataType class tree, the parametric classes
    over their parameters and over every scalar dtype as inner type."""
    classes = [c for c in _subclasses(pl.DataType) if c.__module__.startswith("polars")]
    scalars, parametric, not_series = [], [], []
    for c in classes:
        try:
            d = c()
            if pl.Series("s", [], dtype=d).dtype != d:
                raise TypeError("not a dtype a Series holds")
            scalars.append(d)
        except Exception:
            (parametric if c.__name__ in ("Datetime", "Duration", "Decimal", "List", "Array", "Struct", "Enum",
                                           "Categorical") else not_series).append(c.__name__)
    out = list(scalars)
    out += [pl.Datetime(u, tz) for u in ("ms", "us", "ns") for tz in (None, "UTC", "Europe/Paris")]
    out += [pl.Duration(u) for u in ("ms", "us", "ns")]
    out += [pl.Decimal(10, 2), pl.Decimal(38, 0), pl.Decimal(5, 5)]
    out += [pl.Enum(["x", "y"]), pl.Enum(["y", "x"]), pl.Enum(["x"]),
            pl.Categorical(pl.Categories("d1inv", "ns", pl.UInt8)), pl.Categorical(pl.Categories("d1inv2"))]
    inner = [d for d in {repr(d): d for d in out}.values() if type(d).__name__ != "Object"]
    for d in inner:
        out += [pl.List(d), pl.Array(d, 2), pl.Struct({"a": d, "b": pl.String}), pl.Struct({"b": pl.String, "a": d}),
                pl.Struct({"x": d}), pl.List(pl.List(d)), pl.List(pl.Struct({"a": d})), pl.Struct({"l": pl.List(d)}),
                pl.Array(d, 3), pl.Array(pl.Array(d, 2), 1)]
    out = list({repr(d): d for d in out}.values())  # (a parametric class's defaults are also one of its grid points)
    return out, sorted(set(not_series) - {"Datetime", "Duration", "Decimal", "List", "Array", "Struct", "Enum"})


def _pl_builder(d):
    def build(variant: int = 0):
        s = pl.Series("s", pl_values(d, variant), dtype=d)
        if s.dtype != d:
            raise TypeError(f"polars built {s.dtype!r}")
        return s
    return build


# ------------------------------------------------------------------------------------------- what must be refused
def np_refusal_expected(typestr: str, equals_sized: bool) -> bool:
    """Whether the writer must REFUSE a numpy number type, from its dtype's representation on the running
    platform and from nothing else: `typestr` is numpy's own type string of the dtype without its byte order (kind
    and byte width: `f16` for an x86-64 Linux `long double`, `f8` for the Windows one), `equals_sized` whether numpy
    calls the dtype equal to the dtype that type string names. It is refused when the grammar has no such width
    (`d1_schema.NpTypestr`: no exact record), or when the sized description would rebuild another dtype."""
    return bool(S.problems(S.NpTypestr(), S.text(typestr))) or not equals_sized


def np_facts(t: type) -> tuple[str, bool]:
    """(type string, numpy calls it equal to the dtype of that type string) of a numpy scalar type."""
    d = np.dtype(t)
    typestr = d.str[1:]
    try:
        return typestr, bool(np.dtype(typestr) == d)
    except TypeError:  # (numpy has no dtype of that type string on this platform)
        return typestr, False


def np_number_types() -> list[type]:
    """numpy's number and boolean scalar types (`np.sctypeDict`, every C alias included), by name."""
    return sorted({t for t in np.sctypeDict.values() if issubclass(t, (np.number, np.bool_))}, key=lambda t: t.__name__)


class ListSubclass(list):
    pass


class Float64Subclass(np.float64):
    pass


def fail_closed_cases() -> dict:
    """name -> an object the writer must REFUSE: it holds state the grammar has no exact record for."""
    attrs = pd.Series([1.0])
    attrs.attrs["k"] = 1
    frame = pd.DataFrame({"a": [1.0]})
    frame.attrs["k"] = 1
    loop: list = [1]
    loop.append(loop)
    deep: list = []
    for _ in range(5000):
        deep = [deep]
    import importlib.resources
    import io

    keyless = zoneinfo.ZoneInfo.from_file(io.BytesIO(
        (importlib.resources.files("tzdata.zoneinfo") / "UTC").read_bytes()))  # a zone with no key to rebuild from
    return {
        "list.nested_past_the_recursion_limit": deep,
        "datetime.zone_without_a_key": dt.datetime(2024, 1, 1, tzinfo=keyless),
        "numpy.new_style_dtype": np.array(["a", "b"], dtype=np.dtypes.StringDType()),
        "series.attrs": attrs, "frame.attrs": frame,
        "series.flags": pd.Series([1.0]).set_flags(allows_duplicate_labels=False),
        "index.freq": pd.Series([1.0, 2.0], index=pd.date_range("2024-01-01", periods=2, freq="D")),
        "multiindex": pd.Series([1.0], index=pd.MultiIndex.from_tuples([(1, "a")])),
        "list.contains_itself": loop, "list.subclass": ListSubclass([1]),
        "numpy.structured": np.zeros(1, dtype=[("a", "f4")]),
        # every numpy number type whose representation HERE has no exact record (x86-64 Linux: the 80-bit
        # `longdouble` / `clongdouble`; none where `long double` is the 8-byte IEEE double)
        **{f"numpy.{t.__name__}": t(1) for t in np_number_types() if np_refusal_expected(*np_facts(t))},
        "numpy.scalar_subclass": Float64Subclass(1.5),
        "pandas.sparse": pd.Series(pd.arrays.SparseArray([1.0, 0.0])),
        "arrow.union": pd.Series(pd.arrays.ArrowExtensionArray(pa.nulls(1, pa.sparse_union([pa.field("a", pa.int8())])))),
        "arrow.chunks_with_different_dictionaries": pd.Series(pd.arrays.ArrowExtensionArray(pa.chunked_array(
            [pa.array(["a"]).dictionary_encode(), pa.array(["b"]).dictionary_encode()]))),
        "a type of no library": object(),
    }


# ------------------------------------------------------------------------------------------- the inventory
def cases() -> list[tuple[str, str, object]]:
    out: list = []
    for d in numpy_dtypes():
        label = (f"{d.str}({d.char}){'+meta' if d.metadata else ''}{'+fields' if d.fields else ''}"
                 f"{'+aligned' if d.isalignedstruct else ''}{'+sub' if d.subdtype else ''}")
        out.append((f"np.ndarray:{label}", "numpy", lambda variant=0, d=d: np_sample(d, variant)))
        out.append((f"np.ndarray2d:{label}", "numpy", lambda variant=0, d=d: np_sample(d, variant).reshape(-1, 1)))
        out.append((f"np.scalar:{label}", "numpy", lambda variant=0, d=d: np_sample(d, variant)[0]))
    for label, t in arrow_types():
        out.append((f"pa:{label}", "arrow", lambda variant=0, t=t: pd.Series(
            pd.arrays.ArrowExtensionArray(_arrow_builder(t)(variant)), name="s")))
    pd_cases, _ = pandas_cases()
    out += [(f"pd:{label}", "pandas", build) for label, build in pd_cases if not label.startswith("ArrowDtype(")]
    pl_dtypes, _ = polars_dtypes()
    for d in pl_dtypes:
        out.append((f"pl:{d!r}", "polars", _pl_builder(d)))
    labels = [c[0] for c in out]
    assert len(labels) == len(set(labels)), sorted(x for x in labels if labels.count(x) > 1)[:5]
    return out


def classify(build) -> tuple[str, str]:
    """("exact" | "unobservable" | "failed" | "unconstructible", detail) of one inventory case."""
    try:
        v = build(0)
    except Exception as e:
        return "unconstructible", f"{type(e).__name__}: {e}"[:160]
    C.take_unobservable()
    node = C.observe(v)
    unobs = C.take_unobservable()
    probs, seen = S.value_problems(node)
    if probs or sorted(set(unobs)) != seen:
        return "failed", f"the record is not valid or miscounts its unobservable parts: {probs[:2]} {unobs} {seen}"
    if unobs:
        return "unobservable", "; ".join(sorted(set(unobs)))[:160]
    try:
        ok, why = V.roundtrip(v)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:  # (polars reports a refused import as a panic, a BaseException)
        return "failed", f"round trip raised {type(e).__name__}: {e}"[:200]
    return ("exact", "") if ok else ("failed", why[:200])


def run(stride: int = 1) -> dict:
    """Every inventory case (every stride-th one: the planted-fault runs): {dtypes, exact, unobservable, failed, unconstructible, by_library, reasons, failures}.
    `admitted` = exact + failed (an admitted dtype that does not round-trip is a failure, never unobservable)."""
    out = {"dtypes": 0, "exact": 0, "unobservable": 0, "failed": 0, "unconstructible": 0, "by_library": {},
           "reasons": {}, "failures": [], "status": {}, "cases": []}
    for label, lib, build in cases()[::stride]:
        status, detail = classify(build)
        out["dtypes"] += 1
        out[status] += 1
        out["status"][label] = status
        out["cases"].append({"label": label, "library": lib, "status": status, "detail": detail})
        lib_row = out["by_library"].setdefault(lib, {"exact": 0, "unobservable": 0, "failed": 0, "unconstructible": 0})
        lib_row[status] += 1
        if status == "unobservable":
            key = detail.split("(")[-1].rstrip(")") if "(" in detail else detail
            out["reasons"][key] = out["reasons"].get(key, 0) + 1
        elif status != "exact" and len(out["failures"]) < 40:
            out["failures"].append(f"{status}: {label}: {detail}")
    out["admitted"] = out["exact"] + out["failed"]
    return out
