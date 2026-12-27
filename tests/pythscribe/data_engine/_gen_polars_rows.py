"""The polars row-kernel sweep: every cell runs ONE polars call through `wasm(f)` and the SAME call with the plain
per-element function in its place (`pl.Series.map_elements(s, f, skip_nulls=...)`, polars' own per-row dict, with
NO `return_dtype`: polars infers the result dtype from the values, whatever `f`'s annotation says; a `return_dtype`
the user passes to `map_batches` is passed on both sides), and judges the two results exactly.

Axes (generated, not hand-picked):
  * child dtypes: every polars dtype the K1 polars entry gives a lane (`CHILD_DTYPES`), each as the read field of a
    one-field kernel family, every ordered PAIR through the mixing kernels, and a 5-field mix;
  * values: a per-dtype catalogue (the cloud-rules edge catalogue clipped to the dtype: 0, -0.0, +-1, int64 / uint64
    bounds, 2**53 + 1, 5e-324, 1e300, +-inf, NaN of both signs, '' / NUL / non-BMP / combining marks) and the null
    patterns none / some / all per child;
  * lengths: 0, 1, a chunk boundary (`CHUNK` rows per engine crossing: CHUNK - 1, CHUNK, CHUNK + 1);
  * return lanes: int, float, bool, str, `float | None` (a null child returned), raising rows (None arithmetic,
    ZeroDivisionError);
  * entries / access paths: `select(pl.struct(cols).map_batches(u, return_dtype=...))`, the same in `with_columns`,
    `map_batches` without `return_dtype`, `u(struct_series)`, `u(struct_series, constant)`, a sliced Series, a
    multi-chunk Series;
  * field names that are not identifiers;
  * the result dtype (`dtype/...`): every child dtype x every annotation form of the return (none, the field's
    scalar, `T | None`, `typing.Optional[T]`, a string annotation, every OTHER scalar and its optional form) x result
    patterns (no None, a None first, a None later, every row None, null children) x entries (`map_batches` without
    `return_dtype`, with an explicit `return_dtype`, `wasm(f)(s)`), and the empty Series per annotation;
  * unread children (`unread/...`) of every other polars dtype (logical, nested, binary, Null) beside a read field;
  * schema names (`names/...`): a NUL / an empty / a 10 000-character / a non-BMP name as the read field, an unread
    field, the struct Series' own name, a nested struct's field, a `List(Struct)` child's field, and (the K1 entry)
    a plain Series' name; each such cell runs in a CHILD process, so an abort is observed (verdict DIFFERENT) instead
    of ending the sweep;
  * the refusal shapes (`row.k`, an int key, an absent key, a nested / List / Datetime / Categorical child read, an
    outer-null row, a K1 kernel on a struct);
  * fallback modes: "raise" (the compiled path proven: crossings > 0, or the reason of its refusal) and the default.

Observables: the result's dtype, name, length, every element's type and value (floats by their bits: the NaN sign
and -0.0), null vs NaN; for a raising call the exception's type, `str`, `args` and notes. `main()` prints
the summary: `main([--json out.json])`.
"""
from __future__ import annotations

import itertools
import json
import math
import os
import re
import struct
import sys
import warnings
from dataclasses import dataclass, field
from typing import Any, Callable

CHUNK = 4  # rows per engine crossing in this sweep (`PYTHSCRIBE_ENGINE_CHUNK_ROWS`), so a chunk boundary is cheap

INT_RANGES = {"Int8": (-2**7, 2**7 - 1), "Int16": (-2**15, 2**15 - 1), "Int32": (-2**31, 2**31 - 1),
              "Int64": (-2**63, 2**63 - 1), "UInt8": (0, 2**8 - 1), "UInt16": (0, 2**16 - 1),
              "UInt32": (0, 2**32 - 1), "UInt64": (0, 2**63 - 1)}  # UInt64 >= 2**63: K1's loud refusal (own cells)
CHILD_DTYPES = list(INT_RANGES) + ["Float32", "Float64", "Boolean", "String"]

_INT_CAT = [0, 1, -1, 2, 7, 100, -128, 127, 255, 2**31 - 1, -2**31, 2**53, 2**53 + 1, 2**63 - 1, -2**63]
_FLOAT_CAT = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.0**53, 1e300, -1e300, 5e-324, math.inf, -math.inf,
              math.nan, -math.nan, 3.25]
_STR_CAT = ["", "a", "ab c", "\x00", "é", "é", "\U0001F642", "0123456789", " \t"]


def values(dt: str) -> list:
    if dt in INT_RANGES:
        lo, hi = INT_RANGES[dt]
        return [v for v in _INT_CAT if lo <= v <= hi]
    if dt == "Float32":
        return [v for v in _FLOAT_CAT if not (math.isfinite(v) and abs(v) > 3e38)] + [1e-45, 0.1]
    if dt == "Float64":
        return list(_FLOAT_CAT)
    if dt == "Boolean":
        return [True, False]
    return list(_STR_CAT)


def scalar(dt: str) -> str:
    return "int" if dt in INT_RANGES else "float" if dt.startswith("Float") else "bool" if dt == "Boolean" else "str"


def column(dt: str, n: int, nulls: str, seed: int) -> list:
    """n values of dtype `dt` cycling its catalogue from `seed`; `nulls`: none / some (every third row) / all."""
    cat = values(dt)
    out = [cat[(seed + i) % len(cat)] for i in range(n)]
    if nulls == "all":
        return [None] * n
    if nulls == "some":
        return [None if i % 3 == 1 else v for i, v in enumerate(out)]
    return out


# ------------------------------------------------------------------------------------------- kernels
def num(dt: str, ref: str) -> str:
    """A float-valued expression of the field `ref` (`row["k"]` text) for a child of dtype `dt`."""
    s = scalar(dt)
    return {"int": f"{ref} * 1.0", "float": ref, "bool": f"(1.5 if {ref} else -0.5)", "str": f"len({ref}) * 1.0"}[s]


@dataclass
class Kernel:
    name: str
    src: str
    ret: str          # the annotation's scalar (the polars return dtype)
    consts: tuple = ()


def k_ret(dt: str, key: str, optional: bool) -> Kernel:
    s = scalar(dt)
    ann = f"{s} | None" if optional else s
    return Kernel(f"ret_{s}{'_opt' if optional else ''}",
                  f"def ret(row) -> {ann}:\n    return row[{key!r}]\n", s)


def k_mix(da: str, a: str, db: str, b: str) -> Kernel:
    return Kernel("mix", f"def mix(row) -> float:\n    return {num(da, f'row[{a!r}]')} + {num(db, f'row[{b!r}]')}\n",
                  "float")


def k_div(da: str, a: str, db: str, b: str) -> Kernel:
    return Kernel("div", f"def div(row) -> float:\n    return {num(da, f'row[{a!r}]')} / {num(db, f'row[{b!r}]')}\n",
                  "float")


def k_cmp(da: str, a: str, db: str, b: str) -> Kernel:
    return Kernel("cmp", f"def cmp(row) -> bool:\n    return {num(da, f'row[{a!r}]')} < {num(db, f'row[{b!r}]')}\n",
                  "bool")


def k_branch(da: str, a: str, db: str, b: str) -> Kernel:
    # an int result chosen by a branch on one field, the other read only on one arm
    return Kernel("branch", f"def branch(row) -> int:\n    if {num(da, f'row[{a!r}]')} > 0.5:\n        return 1\n"
                  f"    if {num(db, f'row[{b!r}]')} > 0.5:\n        return 2\n    return 3\n", "int")


def k_str(a: str) -> Kernel:
    return Kernel("strcat", f"def strcat(row) -> str:\n    return row[{a!r}] + \"|\"\n", "str")


def k_const(da: str, a: str) -> Kernel:
    return Kernel("const", f"def const(row, c: float) -> float:\n    return {num(da, f'row[{a!r}]')} * c\n", "float",
                  (2.5,))


# ------------------------------------------------------------------------------------------- cells
@dataclass
class Cell:
    cid: str
    kernel: Kernel
    frame: Callable[[], Any]      # -> polars DataFrame (the inputs)
    cols: list
    entry: str                    # select | with_columns | no_return_dtype | direct | direct_const | sliced | chunked
    expect: str = "compiled"      # compiled | refused (the row entry does not model the shape: the E3 reason)
    tags: dict = field(default_factory=dict)


ENTRIES = ["select", "with_columns", "no_return_dtype", "direct", "sliced", "chunked"]
LENGTHS = [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 2 * CHUNK + 1]


def _frame(spec: dict, n: int, nulls: dict, seed: int):
    import polars as pl

    return pl.DataFrame({k: pl.Series(k, column(dt, n, nulls.get(k, "none"), seed + i), dtype=getattr(pl, dt))
                         for i, (k, dt) in enumerate(spec.items())})


def cells(full: bool = True):
    """The generated cells (each a closure over its inputs)."""
    out = []
    # 1. one-field kernels over every child dtype x null pattern x length x entry; a second, unread child beside it
    for dt in CHILD_DTYPES:
        for nulls in ("none", "some", "all"):
            for n in LENGTHS:
                for entry in ENTRIES:
                    if not full and entry not in ("select", "direct"):
                        continue
                    spec = {"x": dt, "other": "Float64"}
                    k = k_ret(dt, "x", optional=nulls != "none")
                    out.append(Cell(f"ret/{dt}/{nulls}/{n}/{entry}", k,
                                    (lambda spec=spec, n=n, nulls=nulls: _frame(spec, n, {"x": nulls}, 3)),
                                    ["x", "other"], entry))
                if nulls == "none":
                    k = k_ret(dt, "x", optional=False)
                    spec = {"x": dt}
                    # `-> T` returning a null child: the plain call writes null; the engine's output lane cannot
                    # hold it, and the value IS the one given (OQ2 (b)): refused, the default runs the oracle
                    exp = "refused" if n >= 2 else "compiled"
                    out.append(Cell(f"ret_nonopt_null/{dt}/{n}", k,
                                    (lambda spec=spec, n=n: _frame(spec, n, {"x": "some"}, 5)), ["x"], "select",
                                    expect=exp))
    # 2. every ordered pair of child dtypes through the mixing kernels, nulls on either side
    for da, db in itertools.product(CHILD_DTYPES, CHILD_DTYPES):
        for nulls in ({}, {"a": "some"}, {"b": "some"}):
            spec = {"a": da, "b": db}
            for mk in (k_mix, k_div, k_cmp, k_branch):
                if not full and mk is not k_mix and nulls:
                    continue
                k = mk(da, "a", db, "b")
                n = 2 * CHUNK + 1
                nn = "-".join(f"{c}{v}" for c, v in nulls.items()) or "none"
                out.append(Cell(f"pair/{k.name}/{da}/{db}/{nn}", k,
                                (lambda spec=spec, n=n, nulls=nulls: _frame(spec, n, nulls, 7)), ["a", "b"],
                                "select"))
    # 3. strings, constants, a 5-field mix, non-identifier field names
    for nulls in ("none", "some"):
        out.append(Cell(f"strcat/{nulls}", k_str("s"),
                        (lambda nulls=nulls: _frame({"s": "String", "z": "Int8"}, 2 * CHUNK + 1, {"s": nulls}, 1)),
                        ["s", "z"], "select"))
        for dt in CHILD_DTYPES:
            out.append(Cell(f"const/{dt}/{nulls}", k_const(dt, "v"),
                            (lambda dt=dt, nulls=nulls: _frame({"v": dt}, 2 * CHUNK + 1, {"v": nulls}, 2)), ["v"],
                            "direct_const"))
    five = {"i8": "Int8", "u32": "UInt32", "f32": "Float32", "b": "Boolean", "s": "String"}
    src = ("def five(row) -> float:\n    t = " + " + ".join(num(dt, f"row[{k!r}]") for k, dt in five.items())
           + "\n    return t\n")
    for nulls in ({}, {"f32": "some"}, {"s": "some", "b": "some"}):
        for entry in ENTRIES:
            out.append(Cell(f"five/{'-'.join(nulls) or 'none'}/{entry}", Kernel("five", src, "float"),
                            (lambda nulls=nulls: _frame(five, 3 * CHUNK + 2, nulls, 4)), list(five), entry))
    for nm in ("c d", "1x", "", "\U0001F642", "a;b", 'q"uote', "row", "pyths_f0", "_", "é", "x:y", "[k]"):
        spec = {nm: "Float64", "w": "Int64"}
        src = f"def odd(row) -> float:\n    return row[{nm!r}] + row['w'] * 2.0\n"
        out.append(Cell(f"name/{nm!r}", Kernel("odd", src, "float"),
                        (lambda spec=spec: _frame(spec, CHUNK + 1, {nm: "some"} if nm == "c d" else {}, 6)),
                        list(spec), "select"))
    # 3b. skip_nulls=False (child nulls are not outer nulls: the row is still handed over), a Series subclass whose
    # own export and name lie, and every (field dtype, return annotation) cross pair of the identity kernel
    for dt in CHILD_DTYPES:
        k = k_ret(dt, "x", optional=True)
        out.append(Cell(f"skipfalse/{dt}", k, (lambda dt=dt: _frame({"x": dt, "y": "Int8"}, CHUNK + 2, {"x": "some"}, 8)),
                        ["x", "y"], "select", tags={"skip": False}))
        out.append(Cell(f"subclass/{dt}", k, (lambda dt=dt: _frame({"x": dt}, CHUNK + 2, {"x": "some"}, 9)),
                        ["x"], "subclass"))
        for ann in ("int", "float", "bool", "str"):
            if ann == scalar(dt):
                continue
            kk = Kernel(f"cross_{ann}", f"def cross(row) -> {ann} | None:\n    return row['x']\n", ann)
            out.append(Cell(f"cross/{dt}/{ann}", kk, (lambda dt=dt: _frame({"x": dt}, CHUNK + 1, {"x": "some"}, 10)),
                            ["x"], "select", expect="any"))
    # 4. the refusal shapes (the E3 reason; the default fallback must equal the plain call)
    ref = [
        ("attr", "def attr(row) -> float:\n    return row.a + 1.0\n", {"a": "Float64"}),
        ("attr_alias", "def attr_alias(row) -> float:\n    w = row.a\n    return w + row['a']\n", {"a": "Float64"}),
        ("int_key", "def int_key(row) -> float:\n    return row[0] + 1.0\n", {"a": "Float64"}),
        ("absent", "def absent(row) -> float:\n    return row['zz'] + 1.0\n", {"a": "Float64"}),
        ("nested", "def nested(row) -> float:\n    return row['a'] + 1.0\n", None),
        ("list", "def lst(row) -> float:\n    return row['a'] + 1.0\n", None),
        ("datetime", "def dtm(row) -> float:\n    return row['a'] + 1.0\n", None),
        ("categorical", "def cat(row) -> str:\n    return row['a'] + 'x'\n", None),
        ("k1_on_struct", "def k1(x: float) -> float:\n    return x + 1.0\n", {"a": "Float64"}),
        ("either", "def either(row) -> float:\n    return 1.0\n", {"a": "Float64"}),
        ("no_annotation", "def noann(row):\n    return row['a'] + 1.0\n", {"a": "Float64"}),
    ]
    for nm, src, spec in ref:
        out.append(Cell(f"refuse/{nm}", Kernel(nm, src, "str" if nm == "categorical" else "float"),
                        (lambda nm=nm, spec=spec: _refusal_frame(nm, spec)), ["a"], "select", expect="refused"))
        # the same shape over an EMPTY struct: refused under strict as with rows; the default answers as polars does,
        # which calls nothing
        out.append(Cell(f"refuse0/{nm}", Kernel(nm, src, "str" if nm == "categorical" else "float"),
                        (lambda nm=nm, spec=spec: _refusal_frame(nm, spec).head(0)), ["a"], "direct",
                        expect="refused"))
    out.append(Cell("refuse/outer_null", Kernel("on", "def on(row) -> float:\n    return row['a'] + 1.0\n", "float"),
                    _outer_null_series, ["a"], "series", expect="refused"))
    # a row kernel handed a NON-struct polars Series keeps K1's `entry-unregistered` (loud in both modes)
    out.append(Cell("k2_on_plain_series", Kernel("k2p", "def k2p(row) -> float:\n    return row['a'] + 1.0\n", "float"),
                    (lambda: __import__("polars").Series("a", [1.0, 2.0])), ["a"], "series", expect="loud"))
    out.append(Cell("refuse/outer_null_all_opt", Kernel("ono", "def ono(row) -> float | None:\n    return row['a']\n",
                                                        "float"),
                    (lambda: __import__("polars").Series("s", [None, None], dtype=__import__("polars").Struct(
                        {"a": __import__("polars").Float64}))), ["a"], "series", expect="refused"))
    out.append(Cell("uint64_big", Kernel("ub", "def ub(row) -> int:\n    return row['a']\n", "int"),
                    (lambda: __import__("polars").DataFrame({"a": __import__("polars").Series(
                        [1, 2**63], dtype=__import__("polars").UInt64)})), ["a"], "select", expect="refused"))
    out.append(Cell("uint64_null_slot_big", Kernel("ub3", "def ub3(row) -> int | None:\n    return row['a']\n", "int"),
                    _uint64_null_slot, ["a"], "select"))
    out.append(Cell("uint64_top_null", Kernel("ub2", "def ub2(row) -> int | None:\n    return row['a']\n", "int"),
                    (lambda: __import__("polars").DataFrame({"a": __import__("polars").Series(
                        [1, None, 2**63 - 1], dtype=__import__("polars").UInt64)})), ["a"], "select"))
    # the oracle's own arguments: an outer-null row under skip_nulls=False (polars hands `f` None for it), a refused
    # shape called with constants, an all-null result under skip_nulls=False (polars 1.x types it otherwise)
    out.append(Cell("refuse/outer_null_noskip", Kernel("onn", "def onn(row) -> float:\n    return row['a'] + 1.0\n",
                                                        "float"), _outer_null_series, ["a"], "series", expect="refused",
                    tags={"skip": False}))
    out.append(Cell("refuse/attr_const", Kernel("attrc", "def attrc(row, c: float) -> float:\n    return row.a + c\n",
                                                 "float", (2.5,)),
                    (lambda: _frame({"a": "Float64"}, CHUNK + 1, {}, 0)), ["a"], "direct_const", expect="refused"))
    for dt in CHILD_DTYPES:
        k = Kernel("allnone", "def allnone(row) -> float | None:\n    if row['x'] is None:\n        return None\n"
                   "    return None\n", "float")
        for skip in (True, False):
            out.append(Cell(f"allnull/{dt}/skip{skip}", k, (lambda dt=dt: _frame({"x": dt, "y": "Int8"}, CHUNK + 2,
                                                                                  {"x": "some"}, 12)),
                            ["x", "y"], "direct", expect="any", tags={"skip": skip}))
    out += dtype_cells(full)
    out += name_cells()
    out += unread_cells()
    out += deploy_cells()
    out += materialise_cells(full)
    out += str_builder_cells(full)
    out += inventory_cells(full)
    out += route_cells()
    out += tree_cells(full)
    return out


# ------------------------------------------- the deployment and the reader's own refusals (every access path)
def _bad_utf8_frame(where: str):
    """A struct whose `String` child holds bytes that are not UTF-8 (polars does not validate a PyCapsule import;
    the K1 str entry's own case), read (`s`) or not, beside a Float64 field."""
    import polars as pl

    from pythscribe.data._cdata import ExportedArray
    from pythscribe.data import layout as L
    from array import array

    rows = [b"ok", b"\xff", b"fine", b"x\xc3"]
    ends, p = [0], 0
    for r in rows:
        p += len(r)
        ends.append(p)
    bad = pl.Series(ExportedArray(L.UTF8, len(rows), b"".join(rows), None, array("i", ends).tobytes()))
    return pl.DataFrame({"x": [1.5, -0.0, 2.0, 4.0], "s": bad})


def _k1_sub(dt: str, which: str):
    import polars as pl

    s = pl.Series("v", column(dt, CHUNK + 2, "some", 14), dtype=getattr(pl, dt))
    cls = _sub_types()[1] if which == "lying" else _sub_types()[0]
    return cls._from_pyseries(s._s)


def deploy_cells() -> list:
    """The prebuilt-only deployment (`PYTHSCRIBE_NO_JIT`: no runtime compiler, so the projection is refused,
    `compiler-unavailable`, and the default computes the plain call) on the row and the K1 entries; a struct child
    holding invalid UTF-8 (the reader's DATA refusal `invalid-utf8`, loud in both modes, as on the K1 str entry;
    unread: never read, so never refused); a K1 `String` Series under each NAME (polars' own native layout, no
    export: compiled whatever the name)."""
    import polars as pl

    out = []
    k2 = Kernel("nj", "def nj(row) -> float:\n    return row['x'] * 2.0\n", "float")
    k1 = Kernel("nj1", "def nj1(v: float) -> float:\n    return v * 2.0\n", "float")
    for entry in ("select", "direct"):
        out.append(Cell(f"deploy/nojit/rows/{entry}", k2, (lambda: _frame({"x": "Float64", "y": "Int8"}, CHUNK + 1, {},
                                                                           13)),
                        ["x", "y"], entry, expect="refused", tags={"env": {"PYTHSCRIBE_NO_JIT": "1"}}))
    out.append(Cell("deploy/nojit/k1", k1, (lambda: pl.Series("v", [1.5, None, -0.0])), ["v"], "series",
                    expect="refused", tags={"env": {"PYTHSCRIBE_NO_JIT": "1"}}))
    ks = Kernel("bad8", "def bad8(row) -> int:\n    return len(row['s'])\n", "int")
    out.append(Cell("deploy/invalid_utf8/read", ks, (lambda: _bad_utf8_frame("read")), ["x", "s"], "direct",
                    expect="any", tags={"isolate": True}))
    # the plain call builds every row's dict, so an UNREAD invalid child makes polars panic (`PanicException`): the
    # row entry refuses it (the exact fallback raises polars' own exception); the `materialise/` family generates it
    out.append(Cell("deploy/invalid_utf8/unread", k2, (lambda: _bad_utf8_frame("unread")), ["x", "s"], "direct",
                    expect="any", tags={"isolate": True}))
    # the K1 entry over a pl.Series SUBCLASS whose own export lies (reversed) and one that does not: polars' own
    # data is the oracle's, so the engine reads it through polars' own export
    for dt in CHILD_DTYPES:
        kk = Kernel(f"k1sub_{scalar(dt)}", f"def k1sub(v: {scalar(dt)} | None) -> {scalar(dt)} | None:\n    return v\n",
                    scalar(dt))
        for which in ("lying", "plain"):
            out.append(Cell(f"deploy/k1_subclass/{which}/{dt}", kk,
                            (lambda dt=dt, which=which: _k1_sub(dt, which)), ["v"], "series", expect="any"))
    k1s = Kernel("k1s", "def k1s(v: str) -> int:\n    return len(v)\n", "int")
    for key, nm in NAMES.items():
        out.append(Cell(f"deploy/k1_str_name/{key}", k1s, (lambda nm=nm: pl.Series(nm, ["ab", None, "", "\U0001F642"])),
                        [nm], "series", expect="compiled", tags={"isolate": True}))
    return out


# ------------------------------------------- unread children of every other polars dtype (principle 1: every leg)
def _unread_series(kind: str, n: int):
    import datetime
    import decimal

    import polars as pl

    vals = {
        "Datetime": ([datetime.datetime(2020, 1, 1, 12), None], None),
        "Date": ([datetime.date(2020, 1, 1), None], None),
        "Duration": ([datetime.timedelta(days=1), None], None),
        "Time": ([datetime.time(1, 2), None], None),
        "Decimal": ([decimal.Decimal("1.50"), None], pl.Decimal(10, 2)),
        "Categorical": (["a", None], pl.Categorical),
        "Enum": (["a", None], pl.Enum(["a", "b"])),
        "Binary": ([b"\x00a", None], None),
        "List": ([[1, 2], None], None),
        "Array": ([[1, 2], None], pl.Array(pl.Int64, 2)),
        "Struct": ([{"z": 1.0}, None], None),
        "Null": ([None, None], pl.Null),
    }[kind]
    data = [vals[0][i % 2] for i in range(n)]
    return pl.Series("u", data, dtype=vals[1]) if vals[1] is not None else pl.Series("u", data)


UNREAD_KINDS = ["Datetime", "Date", "Duration", "Time", "Decimal", "Categorical", "Enum", "Binary", "List", "Array",
                "Struct", "Null"]


def unread_cells() -> list:
    """A read Float64 field beside an UNREAD child of every other polars dtype: the plain call never reads it; the
    engine compiles, or (where the installed polars cannot export the struct) refuses with the exact fallback."""
    import polars as pl

    out = []
    k = Kernel("unr", "def unr(row) -> float:\n    return row['x'] * 2.0\n", "float")
    for kind in UNREAD_KINDS:
        for entry in ("select", "no_return_dtype", "direct"):
            out.append(Cell(f"unread/{kind}/{entry}", k,
                            (lambda kind=kind: pl.DataFrame({"x": pl.Series("x", [1.5, -0.0, None, 4.0, 5.0]),
                                                             "u": _unread_series(kind, 5)})),
                            ["x", "u"], entry, expect="any"))
    return out


# ------------------------------------------- every child the plain call materialises (round 3, M4)
I64 = 2**63 - 1
DATE_DAYS = (-719162, 2932896)  # date(1, 1, 1), date(9999, 12, 31): CPython's `check_date_args` range
DT_US = (-62135596800 * 10**6, 253402300799999999)  # datetime(1, 1, 1), datetime.max in microseconds
TZS = (None, "UTC", "Pacific/Kiritimati", "America/Adak")  # none, zero, the largest positive and a negative offset
MARGIN_US = 2 * 86400 * 10**6


def _bad_utf8(pos: int, null_slot: bool = False):
    """A 4-row polars `String` Series whose row `pos` holds bytes that are not UTF-8 (polars does not validate a
    PyCapsule import), that row null when `null_slot` (the bytes stay in the buffer)."""
    import polars as pl

    from pythscribe.data._cdata import ExportedArray
    from pythscribe.data import layout as L
    from array import array

    rows = [b"ok", b"fine", b"q", b"zz"]
    rows[pos] = b"\xff" if pos % 2 else b"x\xc3"
    ends, p = [0], 0
    for r in rows:
        p += len(r)
        ends.append(p)
    validity = bytes([0b1111 & ~(1 << pos)]) if null_slot else None
    return pl.Series(ExportedArray(L.UTF8, 4, b"".join(rows), validity, array("i", ends).tobytes()))


def _ints(v: int, pos: int = 1) -> list:
    out = [0, 0, 0, 0]
    out[pos] = v
    return out


def materialise_encodings() -> list:
    """(key, a builder of the 4-row child Series, readable): every polars dtype whose row conversion
    (`any_value_into_py_object`) is partial, at and past each bound of CPython's value range, nested under every
    container, and the dtypes whose conversion is total at their extremes. Derived from the value-range table the
    reader reads (dates, datetimes per unit and time zone, durations per unit), not from a hand list of witnesses."""
    import polars as pl

    enc = []
    for pos in (1, 0):
        enc.append((f"str/bad{pos}", lambda pos=pos: _bad_utf8(pos), True))
    enc.append(("str/bad_null_slot", lambda: _bad_utf8(1, True), True))
    enc.append(("str/good", lambda: pl.Series(["ok", "é", None, "\U0001F642"]), True))
    enc.append(("str/list_bad", lambda: _bad_utf8(1).reshape((2, 2)).cast(pl.List(pl.String)).append(
        pl.Series([["a"], None], dtype=pl.List(pl.String))), False))
    enc.append(("str/array_bad", lambda: _bad_utf8(1).append(_bad_utf8(2).reverse()).reshape((4, 2)), False))
    enc.append(("str/struct_bad", lambda: pl.DataFrame({"q": _bad_utf8(1)}).select(pl.struct("q")).to_series(), False))
    enc.append(("str/list_struct_bad", lambda: pl.DataFrame({"q": _bad_utf8(1)}).select(pl.struct("q")).to_series()
                .reshape((2, 2)).cast(pl.List(pl.Struct({"q": pl.String}))).append(
                    pl.Series([None, []], dtype=pl.List(pl.Struct({"q": pl.String})))), False))
    # two `String` leaves under one field: each position invalid in turn (every leaf is validated, not the first)
    good = (lambda: pl.Series(["ok", "\u00e9", "q", "zz"]))
    enc.append(("str/struct_two_first_bad", lambda: pl.DataFrame({"q": _bad_utf8(1), "r": good()}).select(
        pl.struct("q", "r")).to_series(), False))
    enc.append(("str/struct_two_second_bad", lambda: pl.DataFrame({"q": good(), "r": _bad_utf8(1)}).select(
        pl.struct("q", "r")).to_series(), False))
    enc.append(("str/struct_two_nested_bad", lambda: pl.DataFrame({"q": good(), "r": pl.DataFrame(
        {"i": good(), "j": _bad_utf8(2)}).select(pl.struct("i", "j")).to_series()}).select(
            pl.struct("q", "r")).to_series(), False))
    # a `Struct` without fields (a container with no child: nothing to convert), direct and in a `List`
    enc.append(("struct/empty", lambda: pl.Series([{}, {}, None, {}]), False))
    enc.append(("struct/list_empty", lambda: pl.Series([[{}], [], None, [{}, {}]]), False))
    enc.append(("str/categorical_bad", lambda: _bad_utf8(1).cast(pl.Categorical), False))
    enc.append(("str/categorical_good", lambda: pl.Series(["a", "é", None, "a"]).cast(pl.Categorical), False))
    enc.append(("str/list_good", lambda: pl.Series([["a"], [], None, ["é", None]]), False))
    for key, v in (("lo-1", DATE_DAYS[0] - 1), ("lo", DATE_DAYS[0]), ("hi", DATE_DAYS[1]), ("hi+1", DATE_DAYS[1] + 1)):
        enc.append((f"date/{key}", lambda v=v: pl.Series(_ints(v), dtype=pl.Int32).cast(pl.Date), False))
    enc.append(("date/list_hi+1", lambda: pl.Series([[0], [DATE_DAYS[1] + 1], None, []],
                                                    dtype=pl.List(pl.Int32)).cast(pl.List(pl.Date)), False))
    for unit, per in (("ms", 1000), ("us", 1), ("ns", None)):
        for tz in TZS:
            if per is None:
                pts = {"min": -I64 - 1, "max": I64}
            else:
                lo, hi = -(-DT_US[0] // per), DT_US[1] // per
                pts = {"lo-1": lo - 1, "lo": lo, "hi": hi, "hi+1": hi + 1, "lo+margin": -(-(DT_US[0] + MARGIN_US) // per),
                       "hi-margin": (DT_US[1] - MARGIN_US) // per, "int64max": I64}
            for key, v in pts.items():
                enc.append((f"datetime/{unit}/{tz}/{key}",
                            lambda v=v, unit=unit, tz=tz: pl.Series(_ints(v), dtype=pl.Int64).cast(pl.Datetime(unit, tz)),
                            False))
    lim = I64 // 1000
    for unit in ("ms", "us", "ns"):
        for key, v in (("lim", lim), ("lim+1", lim + 1), ("-lim", -lim), ("-lim-1", -lim - 1), ("max", I64),
                       ("min", -I64 - 1)):
            enc.append((f"duration/{unit}/{key}",
                        lambda v=v, unit=unit: pl.Series(_ints(v), dtype=pl.Int64).cast(pl.Duration(unit)), False))
    for key, v in (("0", 0), ("day-1ns", 86400 * 10**9 - 1)):
        enc.append((f"time/{key}", lambda v=v: pl.Series(_ints(v), dtype=pl.Int64).cast(pl.Time), False))
    try:  # nanoseconds past a day: polars' own cast refuses them; an Arrow import carries them unvalidated
        import pyarrow as pa
    except ImportError:
        pa = None
    if pa is not None:
        for key, v in (("day", 86400 * 10**9), ("max", I64), ("min", -I64 - 1)):
            enc.append((f"time/{key}", lambda v=v: pl.from_arrow(pa.array(_ints(v), pa.int64()).cast(pa.time64("ns"))),
                        False))
    enc.append(("decimal/extremes", lambda: pl.Series(["99999999999999999999999999999999999999", "-1", None, "0"],
                                                      dtype=pl.String).cast(pl.Decimal(38, 0)), False))
    enc.append(("binary/not_utf8", lambda: pl.Series([b"\xff", b"", None, b"\x00"]), False))
    enc.append(("null", lambda: pl.Series([None, None, None, None]), False))
    # a nested struct mixing a String leaf with a leaf only polars' conversion decides (the container's kind is the
    # stronger of its children's)
    enc.append(("mixed/struct_str_date_past", lambda: pl.DataFrame({
        "s": pl.Series(["a", "b", None, "c"]),
        "d": pl.Series(_ints(DATE_DAYS[1] + 1), dtype=pl.Int32).cast(pl.Date)}).select(pl.struct("s", "d")).to_series(),
        False))
    enc.append(("mixed/struct_str_date_ok", lambda: pl.DataFrame({
        "s": pl.Series(["a", "b", None, "c"]),
        "d": pl.Series(_ints(DATE_DAYS[1]), dtype=pl.Int32).cast(pl.Date)}).select(pl.struct("s", "d")).to_series(),
        False))
    enc.append(("date/all_null", lambda: pl.Series([None] * 4, dtype=pl.Date), False))  # (no value to range-check)
    if getattr(pl, "Float16", None) is not None:  # (polars 2.x; polars 1.x reads an Arrow float16 as Float32)
        enc.append(("float16", lambda: pl.Series([1.5, None, -0.0, 65504.0], dtype=pl.Float16), False))
    return enc


def _materialise_frame(build: Callable):
    import polars as pl

    return pl.DataFrame({"x": pl.Series("x", [1.5, -0.0, 2.0, 4.0]), "y": build()})


def materialise_cells(full: bool = True) -> list:
    """Every child encoding (`materialise_encodings`) x read / unread x the entries (`select`, `direct`, and
    `sliced`: rows 1..2, so a bad row 0 is outside the slice the plain call converts)."""
    out = []
    k_unread = Kernel("mat", "def mat(row) -> float:\n    return row['x'] * 2.0\n", "float")
    k_read = Kernel("matr", "def matr(row) -> int:\n    return len(row['y'])\n", "int")
    for key, build, readable in materialise_encodings():
        for entry in ("select", "direct", "sliced") if full else ("direct",):
            out.append(Cell(f"materialise/unread/{key}/{entry}", k_unread, (lambda b=build: _materialise_frame(b)),
                            ["x", "y"], entry, expect="any"))
            if readable:
                out.append(Cell(f"materialise/read/{key}/{entry}", k_read, (lambda b=build: _materialise_frame(b)),
                                ["x", "y"], entry, expect="any"))
    return out


# ------------------------------------------- every dtype class of the installed polars
# The child dtypes come from polars' OWN inventory: every leaf class of `pl.DataType`'s subclass tree (walked, so a
# class a later polars adds is a row here). Each class needs a value builder below; a class with none is a row that
# reports DIFFERENT (a harness error), except the classes that cannot be a struct child, named with the reason.
NOT_A_CHILD = {
    "Object": "polars refuses an Object field in a struct (`nested objects are not allowed`)",
    "Unknown": "polars' placeholder dtype holds no data",
    "List": "a container: the nesting axis", "Array": "a container: the nesting axis",
    "Struct": "a container: the nesting axis",
    "BaseExtension": "the base of `Extension` and of registered extension types: its own row is `Extension`",
}
NESTINGS = ("direct", "list", "array", "struct", "list_struct")
TZ_KEY = "America/New_York"  # a zone resolved through `zoneinfo` (not a fixed offset)
INV_TZS = (None, "UTC", TZ_KEY)
EXT_NAME = "pythscribe.gen.ext"


def dtype_inventory() -> list:
    """Every leaf class of polars' `DataType` tree (polars' own classes only), sorted by name."""
    import polars as pl

    out, todo = {}, [pl.DataType]
    while todo:
        c = todo.pop()
        subs = [k for k in c.__subclasses__() if k.__module__.startswith("polars.")]
        if not subs or c.__name__ == "BaseExtension":
            out[c.__name__] = c
        todo.extend(subs)
    return [out[k] for k in sorted(out)]


def _time_units() -> tuple:
    try:
        import typing

        import polars._typing as T

        return tuple(sorted(typing.get_args(T.TimeUnit)))
    except Exception:  # noqa: BLE001 -- an older polars: the three units it has always had
        return ("ms", "ns", "us")


def _ext_dtype():
    """A registered extension dtype over Int64 (polars 2.x), or None."""
    import polars as pl

    if not hasattr(pl, "BaseExtension") or not hasattr(pl, "register_extension_type"):
        return None

    class GenExt(pl.BaseExtension):
        def __init__(self, storage=pl.Int64, metadata=None):
            super().__init__(EXT_NAME, storage, metadata)

    try:
        pl.register_extension_type(EXT_NAME, GenExt)
    except Exception:  # noqa: BLE001 -- registered already in this process
        pass
    return pl.get_extension_type(EXT_NAME) if hasattr(pl, "get_extension_type") else GenExt


def _cast(vals: list, phys: str, dt: Any):
    import polars as pl

    return lambda: pl.Series(vals, dtype=getattr(pl, phys)).cast(dt)


def inventory_values(cls: type) -> list:
    """(key, the dtype, a builder of its 4-row Series) for the polars dtype class `cls`: a mid-range value set and,
    where the class has a range, a value at its edge or past CPython's (the conversion decides; the generator does
    not say which side). [] for an unknown class (the caller reports it)."""
    import polars as pl

    n = cls.__name__
    I64 = 2**63 - 1
    if n in ("Boolean",):
        return [("v", pl.Boolean, lambda: pl.Series([True, None, False, True]))]
    if n == "Null":
        return [("v", pl.Null, lambda: pl.Series([None] * 4))]
    if n == "Binary":
        return [("v", pl.Binary, lambda: pl.Series([b"\xff", b"", None, b"\x00"]))]
    if n == "String":
        return [("v", pl.String, lambda: pl.Series(["ok", "\u00e9", None, "\U0001F642"]))]
    if n.startswith(("Int", "UInt")):
        dt = getattr(pl, n)
        lo, hi = (0, 2**int(n[4:]) - 1) if n.startswith("UInt") else (-2**(int(n[3:]) - 1), 2**(int(n[3:]) - 1) - 1)
        return [("v", dt, lambda dt=dt, lo=lo, hi=hi: pl.Series([lo, None, 0, hi], dtype=dt))]
    if n.startswith("Float"):
        dt = getattr(pl, n)
        return [("v", dt, lambda dt=dt: pl.Series([1.5, None, -0.0, float("nan")], dtype=dt))]
    if n == "Date":
        return [("v", pl.Date, _cast([0, 19000, None, -1], "Int32", pl.Date)),
                ("past", pl.Date, _cast([0, 2932897, None, 1], "Int32", pl.Date))]
    if n == "Time":
        return [("v", pl.Time, _cast([0, 86400 * 10**9 - 1, None, 1], "Int64", pl.Time))]
    if n == "Datetime":
        out = []
        for unit in _time_units():
            per = {"ms": 10**3, "us": 10**6, "ns": 10**9}[unit]
            for tz in INV_TZS:
                dt = pl.Datetime(unit, tz)
                out.append((f"{unit}/{tz}/v", dt, _cast([0, 1000, None, 1_700_000_000 * per], "Int64", dt)))
                # year 2200: polars converts a zoned value from 2100 on through `to_py_datetime` (Python)
                out.append((f"{unit}/{tz}/y2200", dt, _cast([0, 7_258_118_400 * per, None, 1], "Int64", dt)))
                out.append((f"{unit}/{tz}/max", dt, _cast([0, I64, None, 1], "Int64", dt)))
        return out
    if n == "Duration":
        return [(f"{u}/{k}", pl.Duration(u), _cast(v, "Int64", pl.Duration(u)))
                for u in _time_units() for k, v in (("v", [0, -1000, None, 86400]), ("max", [0, I64, None, -I64 - 1]))]
    if n == "Decimal":
        return [("38_0", pl.Decimal(38, 0), lambda: pl.Series(["99999999999999999999999999999999999999", "-1", None, "0"])
                 .cast(pl.Decimal(38, 0))),
                ("10_2", pl.Decimal(10, 2), lambda: pl.Series(["1.25", "-0.01", None, "12345678.99"])
                 .cast(pl.Decimal(10, 2)))]
    if n == "Categorical":
        return [("v", pl.Categorical, lambda: pl.Series(["a", "\u00e9", None, "a"]).cast(pl.Categorical))]
    if n == "Enum":
        dt = pl.Enum(["a", "b", "\u00e9"])
        return [("v", dt, lambda dt=dt: pl.Series(["a", "\u00e9", None, "b"]).cast(dt))]
    if n == "Map":
        dt = pl.Map(pl.String, pl.Int64)
        return [("v", dt, lambda dt=dt: pl.Series([{"a": 1}, None, {}, {"b": 2, "c": 3}], dtype=dt))]
    if n in ("Extension",):
        ext = _ext_dtype()
        if ext is None:
            return []
        return [("v", ext(), lambda ext=ext: pl.Series([1, 2, None, 4], dtype=pl.Int64).cast(ext()))]
    return []


def _nest(c: Any, how: str):
    """The 4-row Series `c` nested `how` (4 rows each)."""
    import polars as pl

    if how == "direct":
        return c
    df = pl.DataFrame({"q": c})
    if how == "list":
        return df.select(pl.concat_list("q")).to_series()
    if how == "array":
        return c.reshape((4, 1))
    st = df.select(pl.struct("q")).to_series()
    if how == "struct":
        return st
    return pl.DataFrame({"q": st}).select(pl.concat_list("q")).to_series()  # list_struct


def _inv_frame(build: Callable, how: str):
    import polars as pl

    return pl.DataFrame({"x": pl.Series("x", [1.5, -0.0, 2.0, 4.0]), "y": _nest(build(), how)})


def _empty_tzpath() -> str:
    import tempfile

    d = os.path.join(tempfile.gettempdir(), "pythscribe_gen_empty_tzpath")
    os.makedirs(d, exist_ok=True)
    return d


NO_TZ_ENV = "PYTHSCRIBE_GEN_NO_TZDATA"  # the isolated child blocks `import tzdata` (and has an empty `TZPATH`)


def inventory_encodings() -> list:
    """(key, builder, nesting) for every dtype class of `dtype_inventory()` x its values x `NESTINGS`; a class
    without a builder yields (key, None, reason) (a harness error row), one in `NOT_A_CHILD` nothing; a nesting
    polars cannot build for the dtype is dropped with its reason in `INVENTORY_UNBUILT`."""
    enc = []
    INVENTORY_UNBUILT.clear()
    for cls in dtype_inventory():
        if cls.__name__ in NOT_A_CHILD:
            continue
        vals = inventory_values(cls)
        if not vals:
            enc.append((f"{cls.__name__}/no_builder", None, "direct"))
            continue
        for key, _dt, build in vals:
            for how in NESTINGS:
                k = f"{cls.__name__}/{key}/{how}"
                try:
                    _inv_frame(build, how)
                except Exception as e:  # noqa: BLE001 -- polars cannot build this nesting of the dtype
                    INVENTORY_UNBUILT[k] = f"{type(e).__name__}: {str(e).splitlines()[0][:100]}"
                    continue
                enc.append((k, build, how))
    return enc


INVENTORY_UNBUILT: dict = {}


def inventory_cells(full: bool = True) -> list:
    """Every `inventory_encodings()` row x read / unread x the zone database present (this process) / absent (a
    child process: `PYTHONTZPATH` an empty directory, `import tzdata` blocked), on `u(struct_series)`."""
    out = []
    k_unread = Kernel("inv", "def inv(row) -> float:\n    return row['x'] * 2.0\n", "float")
    k_read = Kernel("invr", "def invr(row) -> bool:\n    return row['y'] == row['y']\n", "bool")
    absent = {"PYTHONTZPATH": _empty_tzpath(), NO_TZ_ENV: "1"}
    for key, build, how in inventory_encodings():
        if build is None:
            out.append(Cell(f"inventory/{key}", k_unread, (lambda: None), ["x"], "direct", expect="any",
                            tags={"no_builder": True}))
            continue
        for read, k in (("unread", k_unread), ("read", k_read)):
            for dep in ("present", "absent"):
                tags = {"inventory": True}
                if dep == "absent":
                    tags.update(isolate=True, env=absent)
                out.append(Cell(f"inventory/{read}/{dep}/{key}", k, (lambda b=build, h=how: _inv_frame(b, h)),
                                ["x", "y"], "direct", expect="any", tags=tags))
    return out


CONVERT_BOUND = 4  # the row entry converts at most this many date / time / decimal fields (its documented bound)


def _logical_struct_exports() -> bool:
    """Does the installed polars export a struct with a logical (`Date`) child through the Arrow C stream (the
    judge's own observation, with pyarrow as the consumer)? polars 1.20 does not: the row entry then refuses every
    such struct, whatever else it decides."""
    import polars as pl
    import pyarrow as pa

    s = pl.DataFrame({"x": [1.0], "d": pl.Series([0], dtype=pl.Int32).cast(pl.Date)}).select(pl.struct("x", "d"))
    try:
        pa.chunked_array(s.to_series())
    except Exception:  # noqa: BLE001 -- the stream refused its own arrays
        return False
    return True


def _dictionary_exports() -> bool:
    """Does the installed polars export a `Categorical` Series through the Arrow C stream (the judge's own
    observation, with pyarrow as the consumer)? polars 1.20 does not: the K1 entry then refuses such a Series."""
    import polars as pl
    import pyarrow as pa

    try:
        pa.chunked_array(pl.Series(["a", "b"]).cast(pl.Categorical))
    except Exception:  # noqa: BLE001 -- the stream refused its own arrays
        return False
    return True


def route_cells() -> list:
    """The routed shapes are a contract (`expect="refused"`: the struct refusal, by default the exact fallback,
    never converted and compiled), each beside the read field `x`, unread:

    * an extension-typed child (polars 2.x), direct / in a `List` / beside a `Date` in a nested struct;
    * a child whose row value has no size bound: `Categorical`, `Enum`, `Map`, a date / time / decimal inside a
      `List` / `Array` / `Struct`;
    * more than `CONVERT_BOUND` date / time / decimal fields (`wide/<n>`), with the bound itself compiled
      (`bound/<n>`, n = 1 .. CONVERT_BOUND: `expect="compiled"` where the installed polars exports such a struct).
    Also `convert_cells()` (the conversion pass's own axes)."""
    import polars as pl

    k = Kernel("inv", "def inv(row) -> float:\n    return row['x'] * 2.0\n", "float")
    out = []
    ext = _ext_dtype()
    if ext is not None:
        def e():
            return pl.Series([1, 2, None, 4], dtype=pl.Int64).cast(ext())

        builds = {"direct": e,
                  "list": lambda: _nest(e(), "list"),
                  "struct_with_date": lambda: pl.DataFrame({"q": e(), "d": pl.Series([0, 1, None, 2], dtype=pl.Int32)
                                                            .cast(pl.Date)}).select(pl.struct("q", "d")).to_series()}
        out += [Cell(f"route/extension/{key}/unread", k, (lambda b=b: _materialise_frame(b)), ["x", "y"], "direct",
                     expect="refused") for key, b in builds.items()]

    def d():
        return pl.Series([0, 19000, None, -1], dtype=pl.Int32).cast(pl.Date)

    def dec():
        return pl.Series(["1.25", "-0.01", None, "7"]).cast(pl.Decimal(10, 2))

    unbounded = {"categorical": lambda: pl.Series(["a", "\u00e9", None, "a"]).cast(pl.Categorical),
                 "enum": lambda: pl.Series(["a", "b", None, "a"]).cast(pl.Enum(["a", "b"])),
                 "list_date": lambda: _nest(d(), "list"), "array_date": lambda: _nest(d(), "array"),
                 "struct_date": lambda: _nest(d(), "struct"), "list_struct_date": lambda: _nest(d(), "list_struct"),
                 "list_decimal": lambda: _nest(dec(), "list"),
                 "struct_time": lambda: _nest(pl.Series([0, 1, None, 2], dtype=pl.Int64).cast(pl.Time), "struct")}
    if hasattr(pl, "Map"):
        unbounded["map"] = lambda: pl.Series([{"a": 1}, None, {}, {"b": 2}], dtype=pl.Map(pl.String, pl.Int64))
        unbounded["map_date"] = lambda: pl.Series([None] * 4, dtype=pl.Map(pl.String, pl.Date))
    out += [Cell(f"route/unbounded/{key}/unread", k, (lambda b=b: _materialise_frame(b)), ["x", "y"], "direct",
                 expect="refused") for key, b in unbounded.items()]
    leaves = [d, lambda: pl.Series([0, 10**9, None, -5], dtype=pl.Int64).cast(pl.Datetime("us")), dec,
              lambda: pl.Series([0, 1, None, 2], dtype=pl.Int64).cast(pl.Time),
              lambda: pl.Series([0, -1000, None, 86400], dtype=pl.Int64).cast(pl.Duration("ms")),
              lambda: pl.Series([0, 1000, None, 5], dtype=pl.Int64).cast(pl.Datetime("ms", "UTC"))]

    def frame(n: int):
        cols = {"x": pl.Series("x", [1.5, -0.0, 2.0, 4.0])}
        cols.update({f"c{i}": leaves[i % len(leaves)]() for i in range(n)})
        return pl.DataFrame(cols)

    exports = _logical_struct_exports()
    for n in range(1, CONVERT_BOUND + 3):
        fam, exp = ("bound", "compiled" if exports else "refused") if n <= CONVERT_BOUND else ("wide", "refused")
        out.append(Cell(f"route/{fam}/{n}/unread", k, (lambda n=n: frame(n)), ["x"] + [f"c{i}" for i in range(n)],
                        "direct", expect=exp))
    out += convert_cells()
    return out


CONVERT_ROWS = 1200  # more than two conversion slices of the row entry (512 rows each)


def convert_cells() -> list:
    """The conversion pass over its own axes: WHICH of the converted fields holds the value polars cannot convert
    (each position of 1 .. CONVERT_BOUND fields) x WHERE in the rows it is (the first row, the last row of the
    first slice, the first of the second, the last row), over `CONVERT_ROWS` rows; and the same frames with every
    value convertible (`ok`). The plain call decides (`expect="any"`: never DIFFERENT)."""
    import polars as pl

    k = Kernel("inv", "def inv(row) -> float:\n    return row['x'] * 2.0\n", "float")
    n = CONVERT_ROWS
    rows = {"first": 0, "slice_end": 511, "slice_start": 512, "last": n - 1}

    def frame(width: int, bad_field: int | None, bad_row: int | None):
        cols = {"x": pl.Series("x", [float(i % 7) for i in range(n)])}
        for j in range(width):
            v = [i % 20000 for i in range(n)]
            if j == bad_field:
                v[bad_row] = DATE_DAYS[1] + 1  # one day past date(9999, 12, 31)
            cols[f"c{j}"] = pl.Series(v, dtype=pl.Int32).cast(pl.Date)
        return pl.DataFrame(cols)

    out = []
    # several top-level `String` fields: the invalid value in each position in turn (unread, and the first one read)
    kr = Kernel("invs", "def invs(row) -> float:\n    return row['x'] * 2.0 + len(row['s0'])\n", "float")
    for width in (2, 3):
        for bad in range(width):
            def sframe(width=width, bad=bad):
                cols = {"x": pl.Series("x", [1.5, -0.0, 2.0, 4.0])}
                cols.update({f"s{j}": _bad_utf8(1) if j == bad else pl.Series(["ok", "\u00e9", "q", "zz"])
                             for j in range(width)})
                return pl.DataFrame(cols)

            cols = ["x"] + [f"s{j}" for j in range(width)]
            out.append(Cell(f"strings/w{width}/bad_field{bad}/unread", k, sframe, cols, "direct", expect="any"))
            out.append(Cell(f"strings/w{width}/bad_field{bad}/first_read", kr, sframe, cols, "direct", expect="any"))
    for width in range(1, CONVERT_BOUND + 1):
        cols = ["x"] + [f"c{j}" for j in range(width)]
        out.append(Cell(f"convert/w{width}/ok", k, (lambda w=width: frame(w, None, None)), cols, "direct",
                        expect="any"))
        for bf in range(width):
            for rk, r in rows.items():
                out.append(Cell(f"convert/w{width}/bad_field{bf}/{rk}", k, (lambda w=width, bf=bf, r=r: frame(w, bf, r)),
                                cols, "direct", expect="any"))
    return out


# ------------------------------------------- the whole dtype tree: every container x nesting x field name
# The containers come from polars' OWN inventory: every class of the `DataType` tree marked nested (`NestedType`), and
# every class one of whose built instances holds a dtype as a parameter (an extension over a storage). Each needs a
# wrapper below per child position; a container class with none is a row that reports DIFFERENT (a harness error).
# The name carrier is a `Struct` whose one field has the NAME under test; it sits at depth 0, 1 or 2 under every
# ordered path of container positions, UNREAD beside the read field `x` (the row entry), and the wrapped Series
# itself is handed to a K1 kernel (the K1 entry: the same export). Every cell runs in a CHILD process: an abort is a
# recorded DIFFERENT with its exit status.
TREE_EXT = "pythscribe.gen.tree_ext"


def _tree_ext(storage: Any):
    """An extension dtype over `storage` (polars 2.x), or None."""
    import polars as pl

    if not hasattr(pl, "BaseExtension") or not hasattr(pl, "register_extension_type"):
        return None

    class TreeExt(pl.BaseExtension):
        def __init__(self, storage=pl.Int64, metadata=None):
            super().__init__(TREE_EXT, storage, metadata)

        @classmethod
        def ext_from_params(cls, name, storage, metadata):
            return cls(storage, metadata)

    try:
        pl.register_extension_type(TREE_EXT, TreeExt)
    except Exception:  # noqa: BLE001 -- registered already in this process
        pass
    return TreeExt(storage)


def _wrap_map_value(c: Any):
    import polars as pl

    # (built from a list of key / value structs: no Python value of `c` is needed)
    return pl.DataFrame({"key": pl.Series(["k"] * len(c)), "value": c}).select(
        pl.concat_list(pl.struct("key", "value"))).to_series().cast(pl.Map(pl.String, c.dtype))


def _wrap_map_key(c: Any):
    """`c`'s values as the KEYS of a `Map` (one entry per row; polars builds it from a list of key / value structs,
    and cannot hand a nested key to Python: the plain call's own `TypeError`)."""
    import polars as pl

    return pl.DataFrame({"key": c, "value": pl.Series([1] * len(c))}).select(
        pl.concat_list(pl.struct("key", "value"))).to_series().cast(pl.Map(c.dtype, pl.Int64))


def _wrap_ext(c: Any):
    return c.ext.to(_tree_ext(c.dtype))


# container class name -> {position: wrapper of a 4-row Series into a 4-row Series of the container}
TREE_WRAP: dict = {
    "List": {"list": lambda c: _nest(c, "list")},
    "Array": {"array": lambda c: c.reshape((len(c), 1))},
    "Struct": {"struct": lambda c: _nest(c, "struct")},
    "Map": {"map_value": _wrap_map_value,
            "map_key": lambda c: _wrap_map_key(c)},
    "BaseExtension": {"ext_storage": _wrap_ext},
    "Extension": {},  # (the registered subclasses of `BaseExtension`: its row)
}
TREE_ROUTED = ("map_value", "map_key", "ext_storage")  # positions whose container the row entry routes (a contract)


def tree_containers() -> list:
    """The container classes of the installed polars, derived: `NestedType`'s subclasses, and every class of the
    dtype tree with an instance (from `inventory_values`, or an extension) that holds a dtype parameter."""
    import polars as pl

    def subs(c):
        for k in c.__subclasses__():
            if k.__module__.startswith("polars."):
                yield k
                yield from subs(k)

    def holds_dtype(dt: Any) -> bool:
        return any(isinstance(v, pl.DataType) or (isinstance(v, type) and issubclass(v, pl.DataType))
                   or isinstance(v, (list, tuple)) and any(isinstance(e, pl.Field) for e in v)
                   for v in vars(dt).values())

    out = set()
    nested = getattr(pl.datatypes, "NestedType", None) or getattr(pl.datatypes.classes, "NestedType", None)
    for c in set(subs(pl.DataType)):
        if nested is not None and issubclass(c, nested) and c is not nested:
            out.add(c.__name__)
        if c.__name__ in ("BaseExtension", "Extension") and _tree_ext(pl.Int64) is not None:
            out.add(c.__name__)
    for c in dtype_inventory():  # (the leaf classes: an instance that holds a dtype is a container)
        for _key, dt, _b in (inventory_values(c) if c.__name__ not in NOT_A_CHILD else []):
            if not isinstance(dt, type) and holds_dtype(dt):
                out.add(c.__name__)
    return sorted(out)


def _carrier(nm: str):
    import polars as pl

    return pl.Series([{nm: i} for i in range(4)], dtype=pl.Struct({nm: pl.Int64}))


TREE_UNBUILT: dict = {}


def tree_paths() -> list:
    """(key, wrappers): the carrier direct, under each container position, and under each ordered pair of them
    (outermost first); (key, None) for a container class without a wrapper (a harness error row)."""
    out, pos = [("direct", [])], {}
    for cname in tree_containers():
        if cname not in TREE_WRAP:
            out.append((f"{cname}/no_wrapper", None))
            continue
        pos.update(TREE_WRAP[cname])
    out += [(a, [fa]) for a, fa in pos.items()]
    out += [(f"{a}.{b}", [fb, fa]) for a, fa in pos.items() for b, fb in pos.items()]  # (inner wrapper first)
    return out


def tree_cells(full: bool = True) -> list:
    """Every `tree_paths()` row x `NAMES` (a NUL name refused; any other name compiled, or refused where the path
    holds a routed container) x the row entry (`unread`) / the K1 entry (`k1`); and the categories of `Categorical`
    / `Enum` (a NUL in a category, in a `Categories` name / namespace: data, never a schema string)."""
    import polars as pl

    out = []
    TREE_UNBUILT.clear()
    k = Kernel("inv", "def inv(row) -> float:\n    return row['x'] * 2.0\n", "float")
    k1 = Kernel("k1t", "def k1t(v: float) -> float:\n    return v * 2.0\n", "float")
    for key, wraps in tree_paths():
        if wraps is None:
            out.append(Cell(f"tree/{key}", k, (lambda: None), ["x"], "direct", expect="any", tags={"no_wrapper": True}))
            continue
        if not full and key.count(".") > 0:
            continue
        for nkey, nm in NAMES.items():
            if not full and nkey not in ("nul", "nonbmp"):
                continue

            def build(nm=nm, wraps=wraps):
                c = _carrier(nm)
                for w in wraps:
                    c = w(c)
                return c

            try:
                build()
            except BaseException as e:  # noqa: BLE001 -- polars cannot build this nesting (an error, or its panic)
                if not isinstance(e, Exception) and type(e).__name__ != "PanicException":
                    raise
                TREE_UNBUILT[f"{key}/{nkey}"] = f"{type(e).__name__}: {str(e).splitlines()[0][:100]}"
                continue
            routed = any(p in TREE_ROUTED for p in key.split("."))
            exp = "refused" if _nul(nkey) or routed else "compiled"
            out.append(Cell(f"tree/unread/{key}/{nkey}", k, (lambda b=build: _materialise_frame(b)), ["x", "y"],
                            "direct", expect=exp, tags={"isolate": True, "tree": True}))
            # (the K1 entry: a `Struct` Series is the struct refusal; any other container has no K1 lane, the loud
            # data refusal, decided AFTER polars' export; a NUL name is refused before it)
            struct_root = key.split(".")[0] in ("direct", "struct")
            out.append(Cell(f"tree/k1/{key}/{nkey}", k1, (lambda b=build: b().alias("v")), ["v"], "series",
                            expect="refused" if _nul(nkey) or struct_root else "loud",
                            tags={"isolate": True, "tree": True}))
    cats = {"enum_category_nul": lambda: pl.Series(["a\0b", "c", None, "a\0b"]).cast(pl.Enum(["a\0b", "c"])),
            "categorical_category_nul": lambda: pl.Series(["a\0b", "c", None, "c"]).cast(pl.Categorical)}
    if hasattr(pl, "Categories"):
        cats["categories_name_nul"] = lambda: pl.Series(["a", "c", None, "c"]).cast(
            pl.Categorical(pl.Categories(name="a\0b")))
        cats["categories_namespace_nul"] = lambda: pl.Series(["a", "c", None, "c"]).cast(
            pl.Categorical(pl.Categories(name="q", namespace="a\0b")))
    ks = Kernel("k1s", "def k1s(v: str) -> int:\n    return len(v)\n", "int")
    for key, b in cats.items():
        try:
            b()
        except Exception as e:  # noqa: BLE001
            TREE_UNBUILT[f"categories/{key}"] = f"{type(e).__name__}: {str(e).splitlines()[0][:100]}"
            continue
        out.append(Cell(f"tree/categories/unread/{key}", k, (lambda b=b: _materialise_frame(b)), ["x", "y"], "direct",
                        expect="refused", tags={"isolate": True, "tree": True}))
        # (the K1 entry reads a dictionary column and has no lane for it: the loud refusal AFTER polars' export;
        # where polars cannot export such a column at all, the entry's refusal and the exact fallback)
        out.append(Cell(f"tree/categories/k1/{key}", ks, (lambda b=b: b().alias("v")), ["v"], "series",
                        expect="loud" if _dictionary_exports() else "refused", tags={"isolate": True, "tree": True}))
    return out


# ------------------------------------------- the installed polars' inferred str builder (round 3, M5)
STR_PATTERNS = {"lead0": ["a", None, "b", None, "\x00", None], "lead1": [None, "a", None, "é", "c", None],
                "lead2": [None, None, "a", "b", None, "\U0001F642"], "last": [None] * 5 + ["c"], "all": [None] * 6,
                "full": ["a", "b", "", "d", "e", "f"]}


def str_builder_cells(full: bool = True) -> list:
    """A `str | None` row result whose leading rows are null (none, one, two, all but the last, all) x `skip_nulls`
    x the entries, and a kernel that raises on a row AFTER its first value (polars 1.20-1.35 never call the function
    there): the shape where polars' own inferred `String` builder (`iterator_to_string`) differs by version."""
    import polars as pl

    out = []
    k = Kernel("sbp", "def sbp(row) -> str | None:\n    return row['y']\n", "str")
    kr = Kernel("sbr", "def sbr(row) -> str | None:\n    d = 1.0 / (row['x'] - 3.0)\n    if d < -1.0:\n"
                "        return None\n    return row['y']\n", "str")
    kn = Kernel("sbn", "def sbn(row) -> str:\n    return row['y']\n", "str")
    for key, ys in STR_PATTERNS.items():
        for skip in (True, False):
            for entry in ("direct", "select", "no_return_dtype", "with_columns", "sliced") if full else ("direct",):
                out.append(Cell(f"strbuild/{key}/skip{int(skip)}/{entry}", k,
                                (lambda ys=ys: pl.DataFrame({"x": [0.0, 1.0, 2.0, 4.0, 5.0, 6.0],
                                                             "y": pl.Series(ys, dtype=pl.String)})),
                                ["x", "y"], entry, expect="any", tags={"skip": skip}))
            out.append(Cell(f"strbuild/{key}/skip{int(skip)}/nonopt", kn,
                            (lambda ys=ys: pl.DataFrame({"x": [0.0] * 6, "y": pl.Series(ys, dtype=pl.String)})),
                            ["x", "y"], "direct", expect="any", tags={"skip": skip}))
    for skip in (True, False):  # row 0 None (d = -1/2.5 ... no: x=2.5 -> d=-2), row 1 a value, row 3 ZeroDivisionError
        out.append(Cell(f"strbuild/raise_after/skip{int(skip)}/direct", kr,
                        (lambda: pl.DataFrame({"x": [2.5, 1.0, 0.0, 3.0], "y": ["a", "b", "c", "d"]})),
                        ["x", "y"], "direct", expect="any", tags={"skip": skip}))
    return out


# ------------------------------------------------------------------------------- the result dtype (principle 2)
SCALARS = ("int", "float", "bool", "str")
# (x nulls, y pattern): y "low" -> every row returns None, "mixed" -> None on the even rows (a None FIRST), "late" ->
# None from the middle on (a value first), "high" -> the field itself
RESULT_PATTERNS = [("none", "low"), ("none", "mixed"), ("none", "late"), ("none", "high"), ("some", "mixed"),
                   ("some", "high"), ("all", "high")]
DTYPE_ENTRIES = [("no_return_dtype", None), ("direct", None), ("select", "Float64")]


def annotation_forms(s: str) -> list:
    """Every way a return annotation can name a scalar (the field's own, then every other one), and none."""
    out = ["", s, f"{s} | None", f"Optional[{s}]", f"'{s} | None'"]
    for o in SCALARS:
        if o != s:
            out += [o, f"{o} | None"]
    return out


def k_pick(ann: str) -> Kernel:
    """`row['x']` when `row['y']` is high, else None, under the return annotation `ann` (the result's values are the
    field's own, so the plain call's dtype is the field's polars dtype read back, or Null)."""
    head = "from typing import Optional\n\n\n" if "Optional[" in ann else ""
    sig = f"def pick(row) -> {ann}:" if ann else "def pick(row):"
    return Kernel("pick", f"{head}{sig}\n    if row['y'] > 100.0:\n        return row['x']\n    return None\n", "float")


def _y(n: int, pat: str) -> list:
    hi, lo = 200.0, 0.0
    if pat == "low":
        return [lo] * n
    if pat == "high":
        return [hi] * n
    if pat == "mixed":
        return [lo if i % 2 == 0 else hi for i in range(n)]
    return [hi if i < n // 2 else lo for i in range(n)]  # late


def _dtype_frame(dt: str, n: int, xnulls: str, ypat: str, seed: int):
    import polars as pl

    return pl.DataFrame({"x": pl.Series("x", column(dt, n, xnulls, seed), dtype=getattr(pl, dt)),
                         "y": pl.Series("y", _y(n, ypat), dtype=pl.Float64)})


def dtype_cells(full: bool = True) -> list:
    """The result-dtype family: the dtype is the plain call's (polars infers it from the values), never the
    annotation's; every cell expects EQUAL or REFUSED (an annotation may narrow admission), never DIFFERENT."""
    import polars as pl

    out = []
    n = CHUNK + 2
    for dt in CHILD_DTYPES:
        if not full and dt not in ("Int64", "Float64", "Boolean", "String"):  # (quick: one child dtype per scalar)
            continue
        for ann in annotation_forms(scalar(dt)):
            k = k_pick(ann)
            for xn, yp in RESULT_PATTERNS:
                for entry, rd in DTYPE_ENTRIES:
                    if not full and entry != "no_return_dtype":
                        continue
                    out.append(Cell(f"dtype/{dt}/{ann or 'none'}/{xn}-{yp}/{entry}", k,
                                    (lambda dt=dt, xn=xn, yp=yp: _dtype_frame(dt, n, xn, yp, 11)), ["x", "y"], entry,
                                    expect="any", tags={"rd": getattr(pl, rd) if rd else None}))
    for ann in annotation_forms("float"):  # the empty Series: polars calls nothing (its own ComputeError)
        for entry, rd in DTYPE_ENTRIES:
            out.append(Cell(f"dtype/empty/{ann or 'none'}/{entry}", k_pick(ann),
                            (lambda: _dtype_frame("Float64", 0, "none", "high", 0)), ["x", "y"], entry, expect="any",
                            tags={"rd": getattr(pl, rd) if rd else None}))
    return out


# ------------------------------------------------------------------------- schema names (principle 3: no abort)
NAMES = {"nul": "a\x00b", "nul_last": "ab\x00", "empty": "", "long": "n" * 10000, "nonbmp": "\U0001F642",
         # names polars' expression language reads as patterns (a wildcard, a regex): a field name is a plain string
         "star": "*", "regex": "^.*$", "regex_other": "^a+$"}  # (the last one does not match its own text)


PATTERN_NAMES = ("star", "regex", "regex_other")


def _nul(nm: str) -> bool:
    return "\x00" in NAMES[nm]


def name_cells() -> list:
    """Each NAME at each place polars' export writes a name. A NUL anywhere is refused (the default: the plain call);
    every other name compiles. Every cell runs in a child process (`isolate`)."""
    import polars as pl

    out = []
    n = CHUNK + 1
    for key, nm in NAMES.items():
        start = len(out)
        exp = "refused" if _nul(key) else "compiled"
        read = Kernel("nread", f"def nread(row) -> float:\n    return row[{nm!r}] * 2.0\n", "float")
        other = Kernel("nother", "def nother(row) -> float:\n    return row['x'] * 2.0\n", "float")
        fx = (lambda: pl.Series("x", [1.5, None, -0.0, 4.0, 5.0][:n], dtype=pl.Float64))
        out.append(Cell(f"names/read/{key}", read, (lambda nm=nm: pl.DataFrame({nm: fx(), "w": fx()})), [nm, "w"],
                        "select", expect=exp, tags={"isolate": True}))
        out.append(Cell(f"names/unread/{key}", other, (lambda nm=nm: pl.DataFrame({"x": fx(), nm: fx()})), ["x", nm],
                        "select", expect=exp, tags={"isolate": True}))
        out.append(Cell(f"names/struct_name/{key}", other, (lambda: pl.DataFrame({"x": fx()})), ["x"], "select",
                        expect=exp, tags={"isolate": True, "alias": nm}))
        out.append(Cell(f"names/struct_name_direct/{key}", other,
                        (lambda nm=nm: pl.DataFrame({"x": fx()}).select(pl.struct("x").alias(nm)).to_series()),
                        ["x"], "series", expect=exp, tags={"isolate": True}))
        out.append(Cell(f"names/nested/{key}", other,
                        (lambda nm=nm: pl.DataFrame({"x": fx(), "n": pl.Series([{nm: i} for i in range(n)])})),
                        ["x", "n"], "select", expect=exp, tags={"isolate": True}))
        out.append(Cell(f"names/list_struct/{key}", other,
                        (lambda nm=nm: pl.DataFrame({"x": fx(), "l": pl.Series([[{nm: i}] for i in range(n)])})),
                        ["x", "l"], "select", expect=exp, tags={"isolate": True}))
        # the same name on an unread field of every kind the value pass touches (a `String`, a `List` of them, a
        # nested struct of them, a date, a decimal), and on a `String` field the kernel reads
        kinds = {"string": (lambda: pl.Series(["ok", None, "\u00e9", "zz", "q"][:n])),
                 "list_string": (lambda: pl.Series([["a"], [], None, ["\u00e9", None], ["b"]][:n])),
                 "struct_string": (lambda nm=nm: pl.Series([{nm: "a", "w": "b"}] * n)),
                 "date": (lambda: pl.Series([0, 19000, None, -1, 5][:n], dtype=pl.Int32).cast(pl.Date)),
                 "decimal": (lambda: pl.Series(["1.25", None, "-0.01", "7", "0"][:n]).cast(pl.Decimal(10, 2)))}
        for kind, build in kinds.items():
            cexp = exp if exp == "refused" or kind not in ("date", "decimal") or _logical_struct_exports() else "refused"
            out.append(Cell(f"names/unread_{kind}/{key}", other, (lambda nm=nm, b=build: pl.DataFrame({"x": fx(), nm: b()})),
                            ["x", nm], "select", expect=cexp, tags={"isolate": True}))
        sread = Kernel("nsread", f"def nsread(row) -> int:\n    return len(row[{nm!r}])\n", "int")
        out.append(Cell(f"names/read_string/{key}", sread,
                        (lambda nm=nm: pl.DataFrame({nm: pl.Series(["ok", "\u00e9", "", "zz", "q"][:n]), "w": fx()})),
                        [nm, "w"], "select", expect=exp, tags={"isolate": True}))
        k1 = Kernel("k1n", "def k1n(v: float) -> float:\n    return v * 2.0\n", "float")
        out.append(Cell(f"names/k1_series/{key}", k1, (lambda nm=nm: pl.Series(nm, [1.5, None, -0.0, 4.0])), [nm],
                        "series", expect=exp, tags={"isolate": True}))
        out.append(Cell(f"names/k1_col/{key}", k1, (lambda nm=nm: pl.DataFrame({nm: [1.5, None, -0.0, 4.0]})), [nm],
                        "k1_col", expect=exp, tags={"isolate": True, "rd": None}))
        k1s = Kernel("k1ns", "def k1ns(v: str) -> int:\n    return len(v)\n", "int")
        # (a `String` Series is read in polars' own layout, from Series the reader derives and exports under its own
        # name: the user's name never crosses polars' exporter, so every name compiles, a NUL included)
        out.append(Cell(f"names/k1_str_series/{key}", k1s, (lambda nm=nm: pl.Series(nm, ["ok", None, "\u00e9", "zz"])),
                        [nm], "series", expect="compiled", tags={"isolate": True}))
        if key in PATTERN_NAMES:
            # this harness selects a frame's columns with `pl.col(name)`, which polars expands as a pattern for such
            # a name: these cells hand the UDF the struct Series itself (`DataFrame.to_struct`: no expression), and
            # the one cell whose entry IS a `pl.col(name)` expression is not generated
            for i in range(start, len(out)):
                c = out[i]
                if nm in c.cols and c.entry == "select":
                    out[i] = Cell(c.cid, c.kernel, (lambda f=c.frame: f().to_struct("s")), c.cols, "series", c.expect,
                                  c.tags)
            out[start:] = [c for c in out[start:] if c.entry != "k1_col"]
    return out


def _refusal_frame(nm: str, spec: dict | None):
    import datetime

    import polars as pl

    if spec is not None:
        return _frame(spec, CHUNK + 1, {}, 0)
    if nm == "nested":
        return pl.DataFrame({"a": pl.Series([{"z": 1.0}, {"z": 2.0}])})
    if nm == "list":
        return pl.DataFrame({"a": pl.Series([[1.0], [2.0]])})
    if nm == "datetime":
        return pl.DataFrame({"a": pl.Series([datetime.datetime(2020, 1, 1), None])})
    return pl.DataFrame({"a": pl.Series(["x", "y"], dtype=pl.Categorical)})


def _uint64_null_slot():
    """A UInt64 field whose NULL slot's buffer holds 2**64 - 1 (built by pyarrow, imported without a copy)."""
    import polars as pl
    import pyarrow as pa

    arr = pa.array([1, 2**64 - 1, 3], type=pa.uint64(), mask=pa.array([False, True, False]))
    return pl.DataFrame({"a": pl.from_arrow(arr)})


def _outer_null_series():
    import polars as pl

    return pl.Series("s", [{"a": 1.0}, None, {"a": 3.0}])


# ------------------------------------------------------------------------------------------- running
def _dtype(ret: str):
    import polars as pl

    return {"int": pl.Int64, "float": pl.Float64, "bool": pl.Boolean, "str": pl.String}[ret]


def _plain(fn: Any, skip: bool, args: tuple = ()) -> Callable:
    """The plain call in place of `wasm(fn)`: polars' own per-element `map_elements`, with NO `return_dtype`."""
    import polars as pl

    def g(s):
        return pl.Series.map_elements(s, lambda r: fn(r, *args), skip_nulls=skip)

    return g


def _call(cell: Cell, fn: Any, plain: bool):
    """Run the cell's polars call with `fn` (a WasmUdf), or with the plain per-element call in its place (`plain`):
    the same polars expression either way (a `return_dtype` the cell passes to `map_batches` goes to both)."""
    import polars as pl

    skip = cell.tags.get("skip", True)
    args = cell.kernel.consts if cell.entry == "direct_const" else ()
    # the UDF itself goes to polars (polars calls it with `return_dtype=` first and retries without on a TypeError)
    u = _plain(fn, skip, args) if plain else fn if not args else (lambda s, *a, **k: fn(s, *args, *a, **k))
    rdt = cell.tags["rd"] if "rd" in cell.tags else _dtype(cell.kernel.ret)
    data = cell.frame()
    if isinstance(data, pl.Series):  # a Series handed straight to the UDF (an outer-null struct, a K1 column)
        return u(data)
    if cell.entry == "k1_col":
        c = pl.col(cell.cols[0])
        return data.select(c.map_batches(u) if rdt is None else c.map_batches(u, return_dtype=rdt)).to_series()
    st = pl.struct([pl.col(c) for c in cell.cols])
    if "alias" in cell.tags:
        st = st.alias(cell.tags["alias"])
    if cell.entry in ("select", "with_columns", "no_return_dtype"):
        if cell.entry == "no_return_dtype" or rdt is None:
            e = st.map_batches(u)
        else:
            e = st.map_batches(u, return_dtype=rdt)
        if cell.entry == "with_columns":
            return data.with_columns(out=e)["out"]
        return data.select(e).to_series()
    s = data.select(st).to_series()
    if cell.entry == "sliced":
        s = s.slice(1, max(len(s) - 2, 0))
    elif cell.entry == "chunked":
        s = pl.concat([s, s.slice(1, max(len(s) - 1, 0))], rechunk=False)
    elif cell.entry == "subclass":
        s = _sub_lying(s)  # the SAME receiver on both sides (the plain call reads polars' own data of it)
    return u(s)


def _sub_types():
    import polars as pl

    class Sub(pl.Series):
        pass

    class Lying(pl.Series):
        """A subclass whose own export and name lie (the oracle reads polars' own)."""

        def __arrow_c_stream__(self, requested_schema=None):
            return pl.Series.reverse(self).__arrow_c_stream__(requested_schema)

        @property
        def name(self):
            return "lie"

    return Sub, Lying


class _SubProxy:
    def __getattr__(self, n):
        return getattr(_sub_types()[0], n)


_Sub = _SubProxy()


def _sub_lying(s: Any) -> Any:
    lying = _sub_types()[1]
    return lying._from_pyseries(s._s)


def _bits_list(r: Any) -> list:
    return [_bits(v) for v in r.to_list()]


def _bits(v: Any) -> Any:
    if type(v) is float:
        return ("f", struct.pack("<d", v).hex())
    return (type(v).__name__, v)


def observe(thunk: Callable[[], Any]) -> dict:
    """The exact observation of one call: the Series (dtype, name, elements by type and bits) or the exception."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            r = thunk()
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as e:  # noqa: BLE001 -- the exception IS the observation (polars' PanicException
            # derives from BaseException)
            return {"raised": type(e).__name__, "str": str(e), "args": repr(e.args),
                    "notes": list(getattr(e, "__notes__", []) or []), "reason": getattr(e, "reason", None),
                    "warnings": [w.category.__name__ for w in caught]}
    import polars as pl

    # (the name both as the receiver class reports it and as polars holds it: a subclass may override `name`)
    return {"type": type(r).__name__, "dtype": str(r.dtype), "name": r.name, "pl_name": pl.Series.name.fget(r),
            "len": len(r),
            "values": [_bits(v) for v in r.to_list()]}


ENGINE_NOTE = "raised inside the engine kernel "  # the engine's diagnostic note on a kernel-raised exception


def _strip_reason(o: dict) -> dict:
    """The observation without the refusal metadata (polars re-raises an exception from its expression context
    as a new object: the `reason` attribute does not survive) and without the engine's own diagnostic note (the
    K1 / K2 entries add it to CPython's exception, naming the kernel and the row; the exception's type, text and
    args are CPython's)."""
    out = {k: v for k, v in o.items() if k not in ("reason", "warnings")}
    if "notes" in out:
        out["notes"] = [n for n in out["notes"] if not n.startswith(ENGINE_NOTE)]
    for k in ("str", "args"):  # an object's address in an exception's text (polars 1.x's panic shows a traceback
        if k in out:  # object's `repr`) differs between two calls; the address is not an observable value
            out[k] = _ADDR.sub("0x?", out[k])
    return out


_ADDR = __import__("re").compile(r"0x[0-9a-fA-F]{6,}")


_MODS: dict = {}


def load_kernel(k: Kernel) -> Callable:
    """The kernel as a function of a real module file (the engine binds a kernel's text to its code)."""
    import hashlib
    import importlib.util
    import tempfile

    if k.src in _MODS:
        return _MODS[k.src]
    root = os.environ.get("POLARS_ROWS_KERNEL_DIR") or tempfile.mkdtemp(prefix="plrows_")
    os.environ["POLARS_ROWS_KERNEL_DIR"] = root
    stem = "e6k_" + hashlib.sha256(k.src.encode()).hexdigest()[:16]
    path = os.path.join(root, stem + ".py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(k.src)
    spec = importlib.util.spec_from_file_location(stem, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[stem] = mod
    spec.loader.exec_module(mod)
    fn = next(v for nm, v in vars(mod).items() if callable(v) and not nm.startswith("__")
              and getattr(v, "__module__", None) == stem)
    _MODS[k.src] = fn
    return fn


def run_isolated(cell: Cell) -> dict:
    """`run_cell` in a CHILD process (the same interpreter, environment and kernel directory): a cell that could
    abort the process is observed, never fatal; an abort (any nonzero exit, no record) is DIFFERENT."""
    import subprocess

    here = os.path.dirname(os.path.abspath(__file__))
    code = ("import os, sys, json\n"
            f"if os.environ.get({NO_TZ_ENV!r}): sys.modules['tzdata'] = None  # (no tzdata package)\n"
            "sys.path.insert(0, sys.argv[1]); import _gen_polars_rows as G\n"
            "print('@@' + json.dumps(G.run_cell(G.cell_by_id(sys.argv[2]), isolated=True)))")
    env = os.environ.copy()
    env.setdefault("PYTHSCRIBE_ENGINE_CHUNK_ROWS", str(CHUNK))
    env.update(cell.tags.get("env", {}))  # (before the child starts: `zoneinfo` reads `PYTHONTZPATH` on import)
    # (run from this directory, which holds no package: `-c` puts the working directory first on `sys.path`, so the
    # child imports the package under test exactly as the parent does, from `PYTHONPATH` / the installed one; `-P`
    # would do it too, but CPython 3.10 has no `-P`)
    p = subprocess.run([sys.executable, "-c", code, here, cell.cid], capture_output=True, text=True, env=env,
                       timeout=600, cwd=here)
    line = next((ln for ln in p.stdout.splitlines() if ln.startswith("@@")), None)
    if p.returncode != 0 or line is None:
        return {"cid": cell.cid, "expect": cell.expect, "verdict": "DIFFERENT", "isolated": True,
                "abort": {"rc": p.returncode, "stderr": p.stderr[-400:]}}
    rec = json.loads(line[2:])
    rec["isolated"] = True
    return rec


def _str_builder_refuses(cell: Cell) -> bool:
    """Does the row entry refuse this cell's kernel on the installed polars (an optional `str` result under
    `skip_nulls`, where polars 1.20-1.35's own builder differs: `engine._polars_str_result_truncates`)?"""
    src = cell.kernel.src.split("\n", 1)[0]
    return (cell.kernel.ret == "str" and "-> str | None" in src and cell.tags.get("skip", True)
            and polars_str_result_truncates())


_TRUNC: list = []


def polars_str_result_truncates() -> bool:
    """The judge's OWN observation of the installed polars (not the engine's): does the plain call return fewer rows
    than its input for an inferred `str` result that starts with `None`?"""
    import polars as pl

    if not _TRUNC:
        outs = iter([None, "a", "b"])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = pl.Series([{"p": 0}, {"p": 1}, {"p": 2}]).map_elements(lambda row: next(outs, None), skip_nulls=True)
        _TRUNC.append(len(r) != 3)
    return _TRUNC[0]


OVER_TEXT = "holds a value polars cannot hand the function as a Python object"  # the row entry's refusal text


def plain_of(rec: dict) -> dict:
    return rec.get("plain") or {}


def zone_db() -> str:
    """Does THIS interpreter resolve `TZ_KEY` (a zone database on `TZPATH`, or the `tzdata` package)?"""
    import zoneinfo

    try:
        zoneinfo.ZoneInfo(TZ_KEY)
        return "present"
    except zoneinfo.ZoneInfoNotFoundError:
        return "absent"


def cell_by_id(cid: str) -> Cell:
    pool = (inventory_cells() if cid.startswith("inventory/") else tree_cells() if cid.startswith("tree/")
            else cells(full=True))
    return next(c for c in pool if c.cid == cid)


def run_cell(cell: Cell, isolated: bool = False) -> dict:
    """{cid, verdict, ...}: `EQUAL` (the compiled path, proven by its crossings, equals the plain call), `REFUSED`
    (the strict mode refuses with a reason, and the default mode equals the plain call), `LOUD` (a data refusal
    both ways), or `DIFFERENT` (any other outcome: a value, dtype, exception or count that differs)."""
    if cell.tags.get("no_builder"):
        return {"cid": cell.cid, "verdict": "DIFFERENT", "harness": "a dtype class of the installed polars has no "
                "value builder in `inventory_values` (add one, or name it in NOT_A_CHILD with the reason)"}
    if cell.tags.get("no_wrapper"):
        return {"cid": cell.cid, "verdict": "DIFFERENT", "harness": "a container class of the installed polars has "
                "no wrapper in `TREE_WRAP` (add one per child position)"}
    if cell.tags.get("isolate") and not isolated:
        return run_isolated(cell)
    if cell.expect == "compiled" and _str_builder_refuses(cell):
        # the installed polars builds this result its own way (M5): the row entry refuses it, so EQUAL or REFUSED
        cell = Cell(cell.cid, cell.kernel, cell.frame, cell.cols, cell.entry, "any", cell.tags)
    from pythscribe import wasm
    from pythscribe.data import engine as E

    from pythscribe.decorators import WasmEngineRefusal

    fn = load_kernel(cell.kernel)
    saved_env = {k: os.environ.get(k) for k in cell.tags.get("env", {})}
    os.environ.update(cell.tags.get("env", {}))
    try:
        rec = _run_cell(cell, fn, wasm, E, WasmEngineRefusal)
        panic = _export_callback_panic(rec)
        if panic is not None:
            # polars' Arrow C export was reached and panicked inside its `extern "C"` callback: on the supported polars
            # before 2.2 that panic cannot unwind and aborts the process (what an isolated cell observes as DIFFERENT);
            # a later polars reports it as an error instead. Either way the export was reached: an abort.
            rec["verdict"] = "DIFFERENT"
            rec["abort"] = {"export_callback_panic": panic[:300]}
        if cell.tags.get("inventory"):
            rec["zone_db"] = zone_db()
            # an unread child the plain call converts, refused as unconvertible: the check did not decide it by
            # the conversion (an extension type is routed by design)
            if (cell.cid.startswith("inventory/unread/") and rec["verdict"] == "REFUSED" and "raised" not in plain_of(rec)
                    and "/Extension/" not in cell.cid and OVER_TEXT in str(rec["strict"].get("str", ""))):
                rec["verdict"] = "OVER"
        return rec
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


EXPORT_PANIC = re.compile(r"panic in an Arrow C \w+ callback")  # polars' own error text for a callback that panicked


def _export_callback_panic(rec: dict) -> str | None:
    """The text of a panic polars reported from inside its Arrow C export callback, in the engine's outcomes of the
    cell (the strict and the default call; the plain call exports nothing), else None."""
    for side in ("strict", "default"):
        s = str((rec.get(side) or {}).get("str", ""))
        if EXPORT_PANIC.search(s):
            return s
    return None


UNTYPED_EMPTY = "The output type of the 'map_elements' function cannot be determined"


RESULT_DTYPE = {"bool": "Boolean", "int": "Int64", "float": "Float64", "str": "String"}  # (as `observe` writes it)


def _run_cell(cell: Cell, fn: Any, wasm: Any, E: Any, WasmEngineRefusal: type) -> dict:
    plain = observe(lambda: _call(cell, fn, True))
    E._UDFS.pop(fn, None)
    skip = cell.tags.get("skip", True)
    strict = wasm(fn, fallback="raise", skip_nulls=skip)
    refusals: list = []

    def strict_seen(s, *a, **k):
        """`strict`, its refusals recorded where they are raised: inside a lazy `map_batches` without
        `return_dtype` polars replaces an exception of its schema probe by its own `InvalidOperationError`. The
        binder's refusal of polars' `return_dtype=` keyword (polars retries without it) is not a refusal of the
        call."""
        try:
            return strict(s, *a, **k)
        except WasmEngineRefusal as e:
            if not ("return_dtype" in k and "unexpected keyword argument" in str(e)):
                refusals.append(e)
            raise

    got_strict = observe(lambda: _call(cell, strict_seen, False))
    if refusals and got_strict.get("raised") != "WasmEngineRefusal":
        got_strict["masked_refusal"] = getattr(refusals[0], "reason", None)
    crossings = strict.batch_crossings
    default = wasm(fn, skip_nulls=skip)
    got_default = observe(lambda: _call(cell, default, False))
    rec = {"cid": cell.cid, "expect": cell.expect, "plain": plain, "strict": got_strict, "default": got_default,
           "crossings": crossings, "fallbacks": default.fallbacks}
    default_equal = _strip_reason(got_default) == _strip_reason(plain)
    if UNTYPED_EMPTY in str(plain.get("str", "")) and "masked_refusal" not in got_strict:
        # A column with no row: polars has no value to name the result's type from and raises; the default call does
        # the same. The strict call never runs the body: it is refused as with a row, or its answer has the type the
        # rule returns, and no row. (Without `return_dtype`, polars compares that type with its own guess from a
        # sample, which is Null for a rule that answers None there, and asks for a `return_dtype`.)
        dtype = RESULT_DTYPE[cell.kernel.ret]
        if got_strict.get("raised") == "WasmEngineRefusal":
            rec["reason"] = getattr(refusals[0], "reason", None)  # (polars makes a new exception of it in a query)
            verdict = "REFUSED" if rec["reason"] else "DIFFERENT"
        elif cell.entry == "no_return_dtype" and got_strict.get("raised") == "SchemaError":
            verdict = "EQUAL" if f"expected output type 'Null', got '{dtype}'" in got_strict["str"] else "DIFFERENT"
        else:
            verdict = "EQUAL" if [got_strict.get(k) for k in ("len", "values", "dtype")] == [0, [], dtype] else "DIFFERENT"
        rec["verdict"] = verdict if default_equal else "DIFFERENT"
    elif got_strict.get("raised") == "WasmEngineRefusal" or "masked_refusal" in got_strict:
        # (the default's last fallback; else the strict refusal's: a lazy call that fell back only on polars' schema
        # probe ends with a compiled call)
        rec["reason"] = default.last_fallback_reason or got_strict.get("masked_refusal") or got_strict.get("reason")
        if cell.expect == "loud":
            rec["verdict"] = "LOUD" if got_default.get("raised") == "WasmEngineRefusal" else "DIFFERENT"
        else:
            # refused under "raise"; the default computes the plain call's result on the oracle (counted)
            rec["verdict"] = "REFUSED" if default_equal and default.fallbacks > 0 and rec["reason"] else "DIFFERENT"
    elif _strip_reason(got_strict) == _strip_reason(plain) and default_equal:
        # the compiled path must have run (a struct call with no row runs the oracle: nothing to cross)
        empty = plain.get("len") == 0
        rec["verdict"] = "EQUAL" if (crossings > 0 or empty or "raised" in plain) else "DIFFERENT"
    else:
        rec["verdict"] = "DIFFERENT"
    return rec


def main(argv: list[str]) -> int:
    os.environ.setdefault("PYTHSCRIBE_ENGINE_CHUNK_ROWS", str(CHUNK))
    full = "--quick" not in argv
    out = argv[argv.index("--json") + 1] if "--json" in argv else None
    recs = []
    for c in cells(full):
        try:
            recs.append(run_cell(c))
        except Exception as e:  # noqa: BLE001 -- a harness error is a DIFFERENT cell, never a skip
            recs.append({"cid": c.cid, "verdict": "DIFFERENT", "harness": f"{type(e).__name__}: {e}"})
    counts: dict = {}
    fam: dict = {}
    for r in recs:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        f = fam.setdefault(r["cid"].split("/")[0], {})
        f[r["verdict"]] = f.get(r["verdict"], 0) + 1
    import platform

    import polars as pl

    print(json.dumps({"python": platform.python_version(), "polars": pl.__version__, "cells": len(recs),
                      "verdicts": counts, "families": fam}))
    for r in recs:
        if r["verdict"] == "DIFFERENT":
            print("DIFFERENT", r["cid"], json.dumps({k: r.get(k) for k in ("plain", "strict", "default", "crossings",
                                                                               "harness")})[:600])
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(recs, fh, indent=0)
    return 0 if not counts.get("DIFFERENT") else 1
