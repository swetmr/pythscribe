"""relprep3 (RCA_relprep3.md M1 + M2): the data engine's VERSION ROUTE, generated, on diffkit's `routed` lane.

Under a host-library version the engine does not support, every `engine=wasm` entry computes engine="python"'s
result on the CPython oracle (RELPREP1 item 1). This generator crosses that route against CPython's own call:

  SURFACE      every key of `engine.FALLBACK_ORACLE` that reads a library (checked against the engine at generation:
               a new entry without a spelling here fails closed), by every call spelling of it:
               `Series.map`  s.map(f, engine=wasm) | `udf.series`  wasm(f)(s), s.pipe(wasm(f)) |
               `engine.apply`  df.apply(f, axis=1 / "columns" / 0 / "index", raw=False / True, engine=wasm) |
               `engine.apply.rows`  wasm(g)(df) | `udf.polars`  wasm(f)(pl.Series), pl.col(c).map_batches(wasm(f)) |
               `udf.polars.rows`  wasm(g)(a struct Series)
  VERSIONS     generated from the gate's own bounds (the last of `engine.PANDAS_RANGES`, `POLARS_MIN`): the first
               version above and the last below the range run the full cross; every other unsupported spelling
               (a two-digit minor, a pre-release, the next major) runs every entry on the reference data
  VALUES       THE shared edge-value catalogue (`diffkit/catalogue.py`, relprep5: this generator has no value table
               of its own), as data: 0.0 / -0.0, +-1, +-0.5, 1e300, 5e-324, +-inf, nan of both signs and with a
               payload, a signalling NaN; the int64 bounds and 2**53 (+1), ints past int64 (object), bools; '' / 'a' /
               non-BMP / a lone surrogate / NUL / a combining mark; bytes; None / nan / -nan / pd.NA / pd.NaT in one
               object column; the nullable Int64 / Float64 / boolean and the `str` dtypes with a missing element;
               datetimes with NaT; a categorical; an int / float / str / bytes / list / dict SUBCLASS instance; an
               object defining `__index__` / `__int__` / `__float__` / `__complex__` / `__eq__` / `__hash__`, one
               with each set to None and one with each returning a subclass; empty and 1-element containers; each
               value ALONE (a 1-element column) and every family empty; a named Series on a labelled index, and
               duplicate labels. Every axis is checked against the catalogue's REQUIRED kinds (`K.require`)
  PATHS        each entry's options: `na_action`, a second column (a mixed-dtype row), the axis spelling; the
               caller's own exception state (called normally, and called from inside the caller's `except` block);
               and the ARGUMENT paths (relprep4, RCA_relprep4.md M3): a positional constant, a keyword constant and
               both, on every spelling that takes one (read from the spelling's own tables) x EVERY catalogue cell
               (`diffkit.catalogue`: the one table the data families are built from too), for a callback that logs the
               constant and one that returns it. No constant is spelled outside the catalogue
  OBSERVABLES  the result's exact structure (its exact type, dtype, name, index labels and dtype, every element by
               the judge: exact type, f64 bits, the missing kind), which input OBJECT each result element and each
               callback argument is (`is`), what the callback was handed (type, dtype, labels, elements), every
               constant it was handed (by the judge) and WHICH of the caller's constant objects it is (`is`), the
               callback's exception state at entry (`sys.exception()`, observed by the judge with its whole chain),
               an exception the callback raises (type, message, args by bits, `__context__` / `__cause__`), and an
               exception the callback raises and catches itself (its `__context__`, and the state inside and after
               its handler)

Each row is ONE program statement, identical on both sides; the setup spells an entry on the routed lane
(`engine=wasm`) beside its engine="python" twin (`_ROUTED`). The lane's own rule turns a row that was not ROUTED (a
raise from inside, a compiled crossing, no warning) into `<not-routed>`: RED, never a pass.

  python3.14 tests/differential/diffkit run     --gen tests/differential/generators/version_route_relprep3.py
  python3.14 tests/differential/diffkit sweep   --gen ... --main-pyths <main pyths> --main-repo <main tree>
  python3.14 tests/differential/diffkit mutants --gen ... --mutants tests/differential/generators/version_route_relprep3.mutants.json

`fallback="raise"` (the strict mode) has no CPython twin (CPython never refuses), so it is not a differential row: it
is judged, with the same judge and projection, in tests/pythscribe/data_engine/test_relprep3_route_sweep.py.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

PINS = HERE / "version_route_relprep3.pins.json"

# ---------------------------------------------------------------------------------------------- the catalogue
# THE shared edge-value catalogue (`tests/differential/diffkit/catalogue.py`; RCA_relprep5.md M5). This generator owns
# NO value table: the cells, the setup source that defines their names, and the REQUIRED kinds every axis is checked
# against (`K.require`) are the toolkit's. A value added there reaches the column data AND every constant-argument
# path here; a kind the rules mandate and the catalogue lacks is a generation error for every generator.
K = diffkit.catalogue
PANDAS = ("pandas",)  # what the pandas setup provides beyond `K.SETUP` (the polars setup provides nothing more)
FLOAT_BITS = K.family("float")
INTS = K.family("int")
BIG = K.family("bigint")
STRS = K.family("str")
MISSING = K.family("missing", PANDAS)
OBJECTS = K.family("object")
CELLS = K.cells(PANDAS)
POLARS_CELLS = list(K.cells(()))
VALUES = K.values(())  # the library-free cells' values: what a typed polars column can hold is computed from them
STRS_ENCODABLE = [n for n in STRS if not any(0xD800 <= ord(c) <= 0xDFFF for c in VALUES[n])]  # (UTF-8 columns)


def _floats(names):
    return "[" + ", ".join(CELLS[n] for n in names) + "]"


def _lst(table, names=None):
    return "[" + ", ".join(CELLS[n] for n in (names or table)) + "]"


def pandas_data():
    """{data name: the expression of a FRESH (Series, [its source objects])}: each family whole, each value alone,
    each family empty, and the index / name variants."""
    d = {}
    alone = set()

    def fam(name, objs, dtype, cell=None):
        d[name] = f"_ser({objs}, {dtype!r})"
        if cell is not None:
            alone.add(cell)

    fam("f64", _floats(FLOAT_BITS), "float64")
    fam("i64", _lst(INTS), "int64")
    fam("bool", "[True, False]", "bool")
    fam("obj_big", _lst(BIG), "object")
    fam("obj_missing", _lst(MISSING) + " + [1, 'a']", "object")
    fam("obj_str", _lst(STRS), "object")
    fam("str", _lst(STRS, STRS_ENCODABLE) + " + [None]", "str")
    fam("obj_objects", _lst(OBJECTS), "object")
    fam("obj_floats", _floats(FLOAT_BITS), "object")
    fam("Int64", _lst(INTS) + " + [None]", "Int64")
    fam("Float64", _floats(["p0", "n0", "p05", "pinf"]) + " + [None]", "Float64")
    fam("boolean", "[True, False, None]", "boolean")
    fam("datetime", "[pd.Timestamp('2024-01-02 03:04:05'), pd.NaT]", "datetime64[ns]")
    fam("category", "['a', 'b', None, 'a']", "category")
    for dt in ("float64", "int64", "object", "str", "Int64"):
        fam(f"empty_{dt}", "[]", dt)
    for n in FLOAT_BITS:
        fam(f"one_f64_{n}", _floats([n]), "float64", n)
    for n in INTS:
        fam(f"one_i64_{n}", _lst(INTS, [n]), "int64", n)
    for table in (BIG, STRS, MISSING, OBJECTS):
        for n in table:
            fam(f"one_obj_{n}", _lst(table, [n]), "object", n)
    # fail closed, against THE catalogue and its required kinds: every cell is a column's only element somewhere
    K.require(alone, PANDAS, "version_route_relprep3: the pandas data axis (each value ALONE in a column)")
    d["named_f64"] = f"_ser({_floats(['n0', 'nnan', 'p05'])}, 'float64', index=['p', 'q', 'r'], name='v', iname='ix')"
    d["dup_index_i64"] = "_ser([3, -1, 2], 'int64', index=['p', 'p', 'q'])"
    return d


# the reference data of the reduced crosses (every entry and kernel still runs on them)
REFERENCE = ("f64", "obj_missing", "i64", "named_f64")

POLARS_KINDS = ("float", "int", "str", "bool")  # the setup's `_PL`


def polars_kind(v):
    """The typed polars column (`_PL`: the four dtypes `udf.polars` reads) a VALUE can be an element of, or None."""
    if type(v) is float:
        return "float"
    if type(v) is bool:
        return "bool"
    if type(v) is int:
        return "int" if -2**63 <= v < 2**63 else None
    if type(v) is str:
        return None if any(0xD800 <= ord(c) <= 0xDFFF for c in v) else "str"
    return None


def polars_data():
    """{data name: (kind, the objects' expression)}: each family whole with a null, and EVERY catalogue cell a typed
    column can hold, alone (computed from the cell's value, never listed), and a null alone (the `None` cell)."""
    d = {
        "f64": ("float", _floats(FLOAT_BITS) + " + [None]"),
        "f64_nonull": ("float", _floats(FLOAT_BITS)),
        "i64": ("int", _lst(INTS) + " + [None]"),
        "str": ("str", _lst(STRS, STRS_ENCODABLE) + " + [None]"),
        "bool": ("bool", "[True, False, None]"),
        "empty_f64": ("float", "[]"),
        "empty_i64": ("int", "[]"),
    }
    short = {"float": "f64", "int": "i64", "str": "str", "bool": "bool"}
    alone = set()
    for n in POLARS_CELLS:
        kind = polars_kind(VALUES[n])
        if kind is not None:
            d[f"one_{short[kind]}_{n}"] = (kind, f"[{CELLS[n]}]")
            alone.add(n)
        elif VALUES[n] is None:
            d[f"one_null_{n}"] = ("float", f"[{CELLS[n]}]")
            alone.add(n)
    # (a typed column cannot hold the other cells: they reach polars on the ARGUMENT paths, which carry every cell)
    if {k for k, _o in d.values()} != set(POLARS_KINDS) or not alone:
        raise diffkit.DiffkitError(f"version_route_relprep3: the polars data axis misses a column kind of {POLARS_KINDS}")
    return d


POLARS_DATA = polars_data()

# ------------------------------------------------------------------------------------------------- the setup
COMMON = K.SETUP + r'''
import sys
_ROUTED = globals().get("_DK_ROUTED", False)   # only the routed lane's head defines it
LOG = []
BOOM_AT = [1]


def _tq(x):
    t = type(x)
    return t.__module__ + "." + t.__qualname__


def _state():
    """The exception state the caller's code sees right now, by the judge (the whole chain), or None."""
    e = sys.exception()
    return None if e is None else (_SJ.observe_exception(e), sys.exc_info()[1] is e)


def _which(o, src):
    for j, x in enumerate(src):
        if o is x:
            return j
    return -1


def _ambient(th, amb):
    """Call `th` normally, or from inside the caller's own `except` block (the caller's exception state)."""
    if not amb:
        return th()
    try:
        raise LookupError("ambient", _f("8000000000000000"))
    except LookupError:
        return th()


def run(entry, f, data, amb=False, boom=1, **opts):
    """One row: the entry's call, observed whole. ("ok", the result's structure, which source object and which
    caller constant each result element is, the callback log) or ("raise", the exception by the judge, the log)."""
    del LOG[:]
    BOOM_AT[0] = boom
    s, src = data()
    # the caller's constant OBJECTS, positional then keyword: the callback must be handed these very objects
    csrc = list(opts.get("const", ())) + list((opts.get("kw") or {}).values())
    try:
        r = _ambient(lambda: entry(f, s, **opts), amb)
    except Exception as e:
        return ("raise", _SJ.observe_exception(e), _log(src, csrc))
    els = _elements(r)
    return ("ok", shape(r), [_which(o, src) for o in els], [_which(o, csrc) for o in els], _log(src, csrc))


def _log(src, csrc):
    out = []
    for rec in LOG:
        row = []
        for x in rec:
            tag = x[0] if type(x) is tuple and x and type(x[0]) is str else None
            if tag == "arg" and len(x) == 2:
                row.append(("arg", shape(x[1]), _which(x[1], src)))
            elif tag == "consts" and len(x) == 3:
                # each constant the callback was handed: its value (by the judge) and WHICH caller object it is
                row.append(("consts", [(v, _which(v, csrc)) for v in x[1]],
                            [(n, v, _which(v, csrc)) for n, v in x[2]]))
            else:
                row.append(x)
        out.append(row)
    return out
'''

PANDAS_SETUP = COMMON + r'''
import numpy as np
import pandas as pd
pd.__version__ = %(version)r   # the host version the engine reads; pandas' own code does not


def _ser(objs, dtype, index=None, name=None, iname=None):
    s = pd.Series(objs, dtype=dtype, index=index, name=name)
    if iname is not None:
        s.index.name = iname
    return s, objs


def _frame(s, two):
    d = {"a": s}
    if two:
        d["b"] = list(range(len(s)))
    return pd.DataFrame(d)


def _elements(r):
    if isinstance(r, pd.DataFrame):
        return [o for j in range(r.shape[1]) for o in r.iloc[:, j].tolist()]
    if isinstance(r, pd.Series):
        return r.tolist()
    return [r]


def _index(ix):
    return (_tq(ix), str(ix.dtype), list(ix.names), ix.tolist())


def shape(r):
    """THE projection of a pandas value into builtin values the judge reads exactly (every element stays the object
    pandas hands out: its exact type, f64 bits and missing kind are the judge's to observe)."""
    if isinstance(r, pd.DataFrame):
        return ("DataFrame", _tq(r), [str(t) for t in r.dtypes], _index(r.columns), _index(r.index),
                [r.iloc[:, j].tolist() for j in range(r.shape[1])], sorted(r.attrs.items()),
                r.flags.allows_duplicate_labels)
    if isinstance(r, pd.Series):
        return ("Series", _tq(r), str(r.dtype), r.name, _index(r.index), r.tolist(), sorted(r.attrs.items()),
                r.flags.allows_duplicate_labels)
    if isinstance(r, np.ndarray):
        return ("ndarray", _tq(r), str(r.dtype), list(r.shape), r.tolist())
    return ("value", r)


# ---- the callbacks (element / row / column / raw row): each logs what it was handed and the exception state
def k_probe(x, *a, **k):
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return x


def k_boom(x, *a, **k):
    LOG.append(("call", ("arg", x), _state()))
    if len(LOG) == BOOM_AT[0]:
        raise ValueError("u", _f("fff8000000000000"), 0)
    return x


def k_handled(x, *a, **k):
    try:
        raise KeyError("inner", _f("8000000000000000"))
    except KeyError as e:
        LOG.append(("caught", _SJ.observe_exception(e), _state()))
    LOG.append(("after", _state()))
    return x


def r_probe(row, *a, **k):
    LOG.append(("call", ("arg", row), ("consts", a, sorted(k.items())), _state()))
    return row["a"]


def r_ident(row, *a, **k):
    LOG.append(("call", ("arg", row), ("consts", a, sorted(k.items())), _state()))
    return row


def r_boom(row, *a, **k):
    LOG.append(("call", ("arg", row), _state()))
    if len(LOG) == BOOM_AT[0]:
        raise ValueError("u", _f("fff8000000000000"), 0)
    return row["a"]


def r_handled(row, *a, **k):
    try:
        raise KeyError("inner", _f("8000000000000000"))
    except KeyError as e:
        LOG.append(("caught", _SJ.observe_exception(e), _state()))
    LOG.append(("after", _state()))
    return row["a"]


# `wasm(g)(df)` derives its entry from the kernel's STATIC kind: a row kernel only subscripts its row and has a fixed
# signature (a kernel that passes the row on is an element kernel: `entry-unregistered`, whatever the version)
def f_probe(row):
    LOG.append(("call", ("arg", row["a"]), _state()))
    return row["a"]


def f_probe_c(row, c):
    LOG.append(("call", ("arg", row["a"]), ("consts", (c,), []), _state()))
    return row["a"]


def f_probe_k(row, k=0):
    LOG.append(("call", ("arg", row["a"]), ("consts", (), [("k", k)]), _state()))
    return row["a"]


def f_probe_ck(row, c, k=0):
    LOG.append(("call", ("arg", row["a"]), ("consts", (c,), [("k", k)]), _state()))
    return row["a"]


def f_two(row):
    LOG.append(("call", ("arg", row["a"]), ("arg", row["b"]), _state()))
    return row["b"]


def f_boom(row):
    LOG.append(("call", ("arg", row["a"]), _state()))
    if len(LOG) == BOOM_AT[0]:
        raise ValueError("u", _f("fff8000000000000"), 0)
    return row["a"]


def f_handled(row):
    try:
        raise KeyError("inner", _f("8000000000000000"))
    except KeyError as e:
        LOG.append(("caught", _SJ.observe_exception(e), _state()))
    LOG.append(("after", _state()))
    return row["a"]


def w_probe(r, *a, **k):
    LOG.append(("call", ("arg", r), ("consts", a, sorted(k.items())), _state()))
    return r[0] if len(r) else None


def w_boom(r, *a, **k):
    LOG.append(("call", ("arg", r), _state()))
    if len(LOG) == BOOM_AT[0]:
        raise ValueError("u", _f("fff8000000000000"), 0)
    return r[0] if len(r) else None


def w_handled(r, *a, **k):
    try:
        raise KeyError("inner", _f("8000000000000000"))
    except KeyError as e:
        LOG.append(("caught", _SJ.observe_exception(e), _state()))
    LOG.append(("after", _state()))
    return r[0] if len(r) else None


def c_probe(col, *a, **k):
    LOG.append(("call", ("arg", col), ("consts", a, sorted(k.items())), _state()))
    return col


def c_len(col, *a, **k):
    LOG.append(("call", ("arg", col), ("consts", a, sorted(k.items())), _state()))
    return len(col)


def k_ret(x, *a, **k):
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return k["k"] if k else a[0]


def r_ret(row, *a, **k):
    LOG.append(("call", ("arg", row), ("consts", a, sorted(k.items())), _state()))
    return k["k"] if k else a[0]


def w_ret(r, *a, **k):
    LOG.append(("call", ("arg", r), ("consts", a, sorted(k.items())), _state()))
    return k["k"] if k else a[0]


def c_ret(col, *a, **k):
    LOG.append(("call", ("arg", col), ("consts", a, sorted(k.items())), _state()))
    return k["k"] if k else a[0]


def f_ret_c(row, c):
    LOG.append(("call", ("arg", row["a"]), ("consts", (c,), []), _state()))
    return c


def f_ret_k(row, k=0):
    LOG.append(("call", ("arg", row["a"]), ("consts", (), [("k", k)]), _state()))
    return k


def f_ret_ck(row, c, k=0):
    LOG.append(("call", ("arg", row["a"]), ("consts", (c,), [("k", k)]), _state()))
    return k


# ---- the entries: the routed spelling beside its engine="python" twin
def e_series_map(f, s, na_action=None, kw=None):
    kw = kw or {}
    if _ROUTED:
        return s.map(f, na_action=na_action, engine=wasm, **kw)
    return s.map(f, na_action=na_action, **kw)


def e_wrapper_series(f, s, const=(), kw=None):
    kw = kw or {}
    if _ROUTED:
        return wasm(f)(s, *const, **kw)
    return s.map(lambda x: f(x, *const, **kw))


def e_pipe(f, s, const=(), kw=None):
    kw = kw or {}
    if _ROUTED:
        return s.pipe(wasm(f), *const, **kw)
    return s.pipe(lambda q, *a, **k: q.map(lambda x: f(x, *a, **k)), *const, **kw)


def e_apply(f, s, axis=1, raw=False, const=(), kw=None, two=False):
    kw = kw or {}
    df = _frame(s, two)
    if _ROUTED:
        return df.apply(f, axis=axis, raw=raw, args=const, engine=wasm, **kw)
    return df.apply(f, axis=axis, raw=raw, args=const, **kw)


def e_wrapper_frame(f, s, const=(), kw=None, two=False):
    kw = kw or {}
    df = _frame(s, two)
    if _ROUTED:
        return wasm(f)(df, *const, **kw)
    return df.apply(lambda r: f(r, *const, **kw), axis=1)
'''

POLARS_SETUP = COMMON + r'''
import os
os.environ["POLARS_MAX_THREADS"] = "1"   # both sides; the oracle runs under an address-space cap
import polars as pl
pl.__version__ = %(version)r   # the host version the engine reads; polars' own code does not
_PL = {"float": pl.Float64, "int": pl.Int64, "str": pl.String, "bool": pl.Boolean}


def _pser(objs, kind):
    return pl.Series("v", objs, dtype=_PL[kind]), objs


def _elements(r):
    return r.to_list() if isinstance(r, pl.Series) else [r]


def shape(r):
    """THE projection of a polars value into builtin values the judge reads exactly."""
    if isinstance(r, pl.Series):
        return ("pl.Series", _tq(r), str(r.dtype), r.name, r.to_list())
    return ("value", r)


def p_probe_float(x: float, *a, **k) -> float:
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return x


def p_probe_int(x: int, *a, **k) -> int:
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return x


def p_probe_str(x: str, *a, **k) -> str:
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return x


def p_probe_bool(x: bool, *a, **k) -> bool:
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return x


def p_boom_float(x: float, *a, **k) -> float:
    LOG.append(("call", ("arg", x), _state()))
    if len(LOG) == BOOM_AT[0]:
        raise ValueError("u", _f("fff8000000000000"), 0)
    return x


def p_boom_int(x: int, *a, **k) -> int:
    LOG.append(("call", ("arg", x), _state()))
    if len(LOG) == BOOM_AT[0]:
        raise ValueError("u", _f("fff8000000000000"), 0)
    return x


def p_handled_float(x: float, *a, **k) -> float:
    try:
        raise KeyError("inner", _f("8000000000000000"))
    except KeyError as e:
        LOG.append(("caught", _SJ.observe_exception(e), _state()))
    LOG.append(("after", _state()))
    return x


def p_handled_int(x: int, *a, **k) -> int:
    try:
        raise KeyError("inner", _f("8000000000000000"))
    except KeyError as e:
        LOG.append(("caught", _SJ.observe_exception(e), _state()))
    LOG.append(("after", _state()))
    return x


def p_ret_float(x: float, *a, **k) -> float:
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return k["k"] if k else a[0]


def p_ret_int(x: int, *a, **k) -> int:
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return k["k"] if k else a[0]


def p_ret_str(x: str, *a, **k) -> str:
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return k["k"] if k else a[0]


def p_ret_bool(x: bool, *a, **k) -> bool:
    LOG.append(("call", ("arg", x), ("consts", a, sorted(k.items())), _state()))
    return k["k"] if k else a[0]


# a FIXED signature (no `**k`): under `map_batches` polars first calls the callable with `return_dtype=`, the callback
# refuses the keyword (TypeError), and polars calls again from inside its own `except TypeError` block. So on CPython
# itself these callbacks run with polars' handled TypeError as the current exception: the state the route must equal
def q_probe_float(x: float) -> float:
    LOG.append(("call", ("arg", x), _state()))
    return x


def q_boom_float(x: float) -> float:
    LOG.append(("call", ("arg", x), _state()))
    if len(LOG) == BOOM_AT[0]:
        raise ValueError("u", _f("fff8000000000000"), 0)
    return x


def q_handled_float(x: float) -> float:
    try:
        raise KeyError("inner", _f("8000000000000000"))
    except KeyError as e:
        LOG.append(("caught", _SJ.observe_exception(e), _state()))
    LOG.append(("after", _state()))
    return x


def _T(f):
    return _PL[f.__annotations__["return"].__name__]


# the polars ROW entry (`udf.polars.rows`): the column as the one field `v` of a struct; polars hands a row
# kernel one dict per row (the callback logs the dict it was handed and returns its field)
def s_probe_float(row, *a, **k) -> float:
    LOG.append(("call", ("arg", row), ("consts", a, sorted(k.items())), _state()))
    return row["v"]


def s_probe_int(row, *a, **k) -> int:
    LOG.append(("call", ("arg", row), ("consts", a, sorted(k.items())), _state()))
    return row["v"]


def s_probe_str(row, *a, **k) -> str:
    LOG.append(("call", ("arg", row), ("consts", a, sorted(k.items())), _state()))
    return row["v"]


def s_probe_bool(row, *a, **k) -> bool:
    LOG.append(("call", ("arg", row), ("consts", a, sorted(k.items())), _state()))
    return row["v"]


def s_boom_float(row, *a, **k) -> float:
    LOG.append(("call", ("arg", row), _state()))
    if len(LOG) == BOOM_AT[0]:
        raise ValueError("u", _f("fff8000000000000"), 0)
    return row["v"]


def s_handled_float(row, *a, **k) -> float:
    try:
        raise KeyError("inner", _f("8000000000000000"))
    except KeyError as e:
        LOG.append(("caught", _SJ.observe_exception(e), _state()))
    LOG.append(("after", _state()))
    return row["v"]


def e_struct_rows(f, s, const=(), kw=None, skip_nulls=True):
    kw = kw or {}
    st = pl.DataFrame({"v": s}).select(pl.struct("v")).to_series()
    if _ROUTED:
        return wasm(f, skip_nulls=skip_nulls)(st, *const, **kw)
    # the row entry's oracle is the PLAIN call: polars infers the dtype (no `return_dtype` from the annotation)
    return st.map_elements(lambda r: f(r, *const, **kw), skip_nulls=skip_nulls)


def e_wrapper_polars(f, s, const=(), kw=None, skip_nulls=True):
    kw = kw or {}
    if _ROUTED:
        return wasm(f, skip_nulls=skip_nulls)(s, *const, **kw)
    return s.map_elements(lambda x: f(x, *const, **kw), skip_nulls=skip_nulls, return_dtype=_T(f))


def e_map_batches(f, s, skip_nulls=True):
    # `wasm(f)` is a callable (batch, *constants, **constants): its twin takes the same call. polars hands it the
    # batch and `return_dtype=` (and retries without it on a TypeError), so those are the only constants here
    g = wasm(f, skip_nulls=skip_nulls) if _ROUTED else (
        lambda q, *a, **k: q.map_elements(lambda x: f(x, *a, **k), skip_nulls=skip_nulls, return_dtype=_T(f)))
    return pl.DataFrame({"v": s}).select(pl.col("v").map_batches(g, return_dtype=_T(f))).to_series()
'''

# ------------------------------------------------------------------------------- the surface and its options
# THE argument paths of a call: a positional constant, a keyword constant, and both. Every constant a row passes is
# a catalogue cell (`arg_opts`): no constant is spelled anywhere else in this generator.
ARG_PATHS = ("c", "k", "ck")
# the cells the OPTION cross passes (options x kernels x reference data x the caller's exception state): a negative
# int on the positional path and -0.0 on the keyword path. The VALUE cross (`arg_cross`) passes every cell on every path
ARG_REFERENCE = {"c": "im1", "k": "n0"}


def arg_opts(path, cell_c=None, cell_k=None):
    """The options that pass catalogue cells on argument path `path` ("" = no constant)."""
    out = {}
    if "c" in path:
        out["const"] = f"({CELLS[cell_c or ARG_REFERENCE['c']]},)"
    if "k" in path:
        out["kw"] = f"{{'k': {CELLS[cell_k or ARG_REFERENCE['k']]}}}"
    return out


CONSTS = [(p, arg_opts(p)) for p in ("",) + ARG_PATHS]
ELEMENT_KERNELS = [("probe", "k_probe", {}), ("boom1", "k_boom", {"boom": "1"}), ("boom2", "k_boom", {"boom": "2"}),
                   ("handled", "k_handled", {})]
ROW_KERNELS = [("probe", "r_probe", {}), ("ident", "r_ident", {}), ("boom1", "r_boom", {"boom": "1"}),
               ("boom2", "r_boom", {"boom": "2"}), ("handled", "r_handled", {})]
# (the constants and the second column are part of a frame kernel's fixed signature, so they are kernels here)
FRAME_KERNELS = [("probe", "f_probe", {}), ("boom1", "f_boom", {"boom": "1"}), ("boom2", "f_boom", {"boom": "2"}),
                 ("handled", "f_handled", {}), ("probe_c", "f_probe_c", arg_opts("c")),
                 ("probe_k", "f_probe_k", arg_opts("k")), ("probe_ck", "f_probe_ck", arg_opts("ck")),
                 ("two", "f_two", {"two": "True"})]
RAW_KERNELS = [("probe", "w_probe", {}), ("boom1", "w_boom", {"boom": "1"}), ("handled", "w_handled", {})]
COL_KERNELS = [("probe", "c_probe", {}), ("len", "c_len", {})]

# spelling -> (the FALLBACK_ORACLE entry it reaches, the setup's entry function, its kernels, its option variants)
PANDAS_SPELLINGS = {
    "series_map": ("Series.map", "e_series_map", ELEMENT_KERNELS,
                   [("", {}), ("ign", {"na_action": "'ignore'"}), ("k", arg_opts("k")),
                    ("ignk", dict(arg_opts("k"), na_action="'ignore'"))]),
    "wrapper_series": ("udf.series", "e_wrapper_series", ELEMENT_KERNELS, CONSTS),
    "pipe": ("udf.series", "e_pipe", ELEMENT_KERNELS, CONSTS),
    "apply_rows": ("engine.apply", "e_apply", ROW_KERNELS,
                   [(n + t, dict(o, **x)) for n, o in CONSTS
                    for t, x in (("", {}), ("2", {"two": "True"}), ("col", {"axis": "'columns'"}))]),
    "wrapper_frame": ("engine.apply.rows", "e_wrapper_frame", FRAME_KERNELS, [("", {})]),
    "apply_axis0": ("engine.apply", "e_apply", COL_KERNELS,
                    [(n + t, dict(o, **x)) for n, o in CONSTS
                     for t, x in (("", {"axis": "0"}), ("idx", {"axis": "'index'"}), ("2", {"axis": "0", "two": "True"}))]),
    "apply_raw": ("engine.apply", "e_apply", RAW_KERNELS,
                  [(n + t, dict(o, **x)) for n, o in CONSTS
                   for t, x in (("", {"raw": "True"}), ("2", {"raw": "True", "two": "True"}),
                                ("ax0", {"raw": "True", "axis": "0"}))]),
}
POLARS_KERNELS = {"float": [("probe", "p_probe_float", {}), ("boom1", "p_boom_float", {"boom": "1"}),
                            ("boom2", "p_boom_float", {"boom": "2"}), ("handled", "p_handled_float", {}),
                            ("fixed_probe", "q_probe_float", {}), ("fixed_boom1", "q_boom_float", {"boom": "1"}),
                            ("fixed_handled", "q_handled_float", {})],
                  "int": [("probe", "p_probe_int", {}), ("boom1", "p_boom_int", {"boom": "1"}),
                          ("handled", "p_handled_int", {})],
                  "str": [("probe", "p_probe_str", {})], "bool": [("probe", "p_probe_bool", {})]}
POLARS_OPTS = [(n + t, dict(o, **x)) for n, o in CONSTS for t, x in (("", {}), ("noskip", {"skip_nulls": "False"}))]
POLARS_SPELLINGS = {"wrapper_polars": ("udf.polars", "e_wrapper_polars", POLARS_OPTS),
                    "map_batches": ("udf.polars", "e_map_batches", [("", {}), ("noskip", {"skip_nulls": "False"})]),
                    "struct_rows": ("udf.polars.rows", "e_struct_rows", POLARS_OPTS)}
# the struct spelling's callbacks are row kernels (one dict per row), per data kind like the element ones
STRUCT_KERNELS = {"float": [("probe", "s_probe_float", {}), ("boom1", "s_boom_float", {"boom": "1"}),
                            ("handled", "s_handled_float", {})],
                  "int": [("probe", "s_probe_int", {})], "str": [("probe", "s_probe_str", {})],
                  "bool": [("probe", "s_probe_bool", {})]}

# ---- the VALUE cross of the argument paths (RCA_relprep4.md M3): every catalogue cell on every argument path of
# every spelling that has one, for a callback that logs the constant it was handed and one that RETURNS it.
# kernel family -> (the logging callback, the returning callback); a frame kernel's signature is fixed, so its
# callbacks are per path; a polars callback is typed, so they are per data kind
ARG_KERNELS = {"element": ("k_probe", "k_ret"), "row": ("r_probe", "r_ret"), "raw": ("w_probe", "w_ret"),
               "col": ("c_probe", "c_ret")}
ARG_FAMILY = {"series_map": "element", "wrapper_series": "element", "pipe": "element", "apply_rows": "row",
              "wrapper_frame": "frame", "apply_axis0": "col", "apply_raw": "raw"}
ARG_DATA = {"pandas": "named_f64", "polars": "f64"}  # reference data (a labelled Series; every float edge and a null)


def arg_paths(kernels, variants):
    """The argument paths a spelling HAS, read from its own kernel and option tables (never listed by hand): "c" if
    any of its rows passes a positional constant, "k" a keyword constant, "ck" both."""
    opts = [o for _n, _f, o in kernels] + [o for _n, o in variants]
    has_c, has_k = any("const" in o for o in opts), any("kw" in o for o in opts)
    return [p for p in ARG_PATHS if ("c" not in p or has_c) and ("k" not in p or has_k)]


def arg_cross(lib):
    """(spelling, the entry function, the callback's row name, the callback, the variant name, the options) for
    every cell x path x callback of `lib`. A generation error if a path of a spelling misses a catalogue cell."""
    out, seen = [], {}
    if lib == "pandas":
        for sp, (_entry, fn, kernels, variants) in PANDAS_SPELLINGS.items():
            base = {k: v for k, v in variants[0][1].items() if k not in ("const", "kw")}  # (the axis / raw spelling)
            for path in arg_paths(kernels, variants):
                fam = ARG_FAMILY[sp]
                pair = (f"f_probe_{path}", f"f_ret_{path}") if fam == "frame" else ARG_KERNELS[fam]
                for cell in CELLS:
                    for kname, kfn in zip(("argprobe", "argret"), pair):
                        out.append((sp, fn, kname, kfn, f"{path}-{cell}", dict(base, **arg_opts(path, cell, cell))))
                        seen.setdefault((sp, path), set()).add(cell)
    else:
        sp, (_entry, fn, variants) = "wrapper_polars", POLARS_SPELLINGS["wrapper_polars"]
        kind = POLARS_DATA[ARG_DATA["polars"]][0]
        for path in arg_paths([], variants):
            for cell in POLARS_CELLS:
                for kname, kfn in (("argprobe", f"p_probe_{kind}"), ("argret", f"p_ret_{kind}")):
                    out.append((sp, fn, kname, kfn, f"{path}-{cell}", arg_opts(path, cell, cell)))
                    seen.setdefault((sp, path), set()).add(cell)
    # fail closed, against THE shared catalogue (RCA_relprep5.md M5): each path must carry every cell its setup can
    # spell AND every kind the rules require (`K.require` computes both; neither is read from the loops above)
    provides = PANDAS if lib == "pandas" else ()
    if not seen:
        raise diffkit.DiffkitError("version_route_relprep3: an argument path does not carry the whole catalogue: {}")
    for (sp, path), carried in seen.items():
        K.require(carried, provides, f"version_route_relprep3: the argument path {sp}.{path}")
    return out


def _engine():
    sys.path.insert(0, str(REPO))
    try:
        from pythscribe.data import engine as E
    finally:
        sys.path.pop(0)
    return E


def versions(E):
    """{lib: [(version, full cross?)]}: every UNSUPPORTED spelling, from the gate's own bounds; each is checked
    against the gate itself (a spelling the gate admits is a generator error). pandas: from the bounds of the gate's
    LAST supported range (`E.PANDAS_RANGES`); every spelling below it is also outside the floor range (2.2.x)."""
    lo, below = E.PANDAS_RANGES[-1]
    pandas = [(f"{below[0]}.{below[1]}.1", True), (f"{lo[0] - 1}.3.3", True), (f"{below[0]}.{below[1]}.0", False),
              (f"{below[0]}.{below[1]}.0rc1", False), (f"{below[0]}.{below[1] * 10}.0", False),
              (f"{below[0] + 1}.0.0", False),
              (f"{lo[0]}.{lo[1] - 1}.9" if lo[1] else f"{lo[0] - 1}.99.0", False)]
    plo = E.POLARS_MIN
    polars = [(f"{plo[0]}.{plo[1] - 1}.0", True), (f"{plo[0] - 1}.99.0", False), (f"{plo[0]}.{plo[1] - 1}.9rc1", False)]
    for lib, rows in (("pandas", pandas), ("polars", polars)):
        for v, _full in rows:
            if E.version_refusal(lib, v) is None:
                raise diffkit.DiffkitError(f"version_route_relprep3: the gate ADMITS {lib} {v}: not an unsupported version")
    return {"pandas": pandas, "polars": polars}


def _opts(*dicts):
    out = {}
    for d in dicts:
        out.update(d)
    return "".join(f", {k}={v}" for k, v in sorted(out.items()))


_ROW_ARGS: dict = {}
GROUP_ROWS = 250


def row_args():
    """{case id: {"c": the catalogue cell the row passes as its positional constant or None, "k": likewise its
    keyword constant}}: what each generated row carries on each argument path (read by the mutant control, which
    requires a constant mutant to be killed by exactly the rows that carry its value on its path)."""
    for _case in cases():
        pass
    return dict(_ROW_ARGS)


def _note_args(cid, opts, cell=None):
    _ROW_ARGS[cid] = {"c": (cell or ARG_REFERENCE["c"]) if "const" in opts else None,
                      "k": (cell or ARG_REFERENCE["k"]) if "kw" in opts else None}


def cases():
    E = _engine()
    reached = {v[0] for v in PANDAS_SPELLINGS.values()} | {v[0] for v in POLARS_SPELLINGS.values()}
    surface = set(E.FALLBACK_ORACLE) - {"udf.scalar"}  # `udf.scalar` reads no library: it has no version gate
    if reached != surface:
        raise diffkit.DiffkitError(f"version_route_relprep3: the spellings reach {sorted(reached)} but the engine's "
                                   f"fallback table has {sorted(surface)}: add a spelling for every entry")
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    vs = versions(E)
    pdata = pandas_data()

    rows_in: dict = {}

    def emit(cid, expr, setup, group):
        # one PROGRAM holds at most GROUP_ROWS rows: `wasm(g)(df)` reads its kernel's kind from the module source on
        # every call (`engine.kernel_kind`), so a program's time grows with the square of its rows
        n = rows_in[group] = rows_in.get(group, 0) + 1
        return diffkit.case(cid, expr, setup=setup, lanes=("routed",), group=f"{group}-{(n - 1) // GROUP_ROWS}",
                            label=expr, pins=pins.get(cid, {}))

    for version, full in vs["pandas"]:
        setup = PANDAS_SETUP % {"version": version}
        for sp, (_entry, fn, kernels, variants) in PANDAS_SPELLINGS.items():
            group = f"pandas-{version}-{sp}"
            for dname in (pdata if full else REFERENCE):
                if fn == "e_apply" and dname.startswith("empty_"):
                    continue  # pandas answers an empty axis itself, before it calls any engine: there is no route
                for kname, kfn, kopt in kernels:
                    for vname, vopt in (variants if full else variants[:1]):
                        # the option cross runs on the reference data; every other datum runs the default options
                        if vname and dname not in REFERENCE:
                            continue
                        for amb in (False, True):
                            if amb and dname not in REFERENCE:
                                continue
                            cid = f"VR.pandas-{version}.{sp}.{dname}.{kname}.{vname or 'd'}.{'amb' if amb else 'plain'}"
                            expr = (f"run({fn}, {kfn}, lambda: {pdata[dname]}"
                                    + _opts(kopt, vopt, {"amb": "True"} if amb else {}) + ")")
                            _note_args(cid, dict(kopt, **vopt))
                            yield emit(cid, expr, setup, group)
        if full:
            dname = ARG_DATA["pandas"]
            for sp, fn, kname, kfn, vname, opts in arg_cross("pandas"):
                cid = f"VR.pandas-{version}.{sp}.{dname}.{kname}.{vname}.plain"
                expr = f"run({fn}, {kfn}, lambda: {pdata[dname]}" + _opts(opts) + ")"
                _note_args(cid, opts, vname.split("-", 1)[1])
                yield emit(cid, expr, setup, f"pandas-{version}-{sp}")
    for version, full in vs["polars"]:
        setup = POLARS_SETUP % {"version": version}
        for sp, (_entry, fn, variants) in POLARS_SPELLINGS.items():
            group = f"polars-{version}-{sp}"
            for dname, (kind, objs) in POLARS_DATA.items():
                if not full and dname not in ("f64", "i64"):
                    continue
                for kname, kfn, kopt in (STRUCT_KERNELS if sp == "struct_rows" else POLARS_KERNELS)[kind]:
                    for vname, vopt in (variants if full else variants[:1]):
                        if vname and dname not in ("f64", "i64"):
                            continue
                        if kname.startswith("fixed_") and ("const" in vopt or "kw" in vopt):
                            continue  # a fixed signature takes no constants
                        for amb in (False, True):
                            if amb and dname not in ("f64", "i64"):
                                continue
                            cid = f"VR.polars-{version}.{sp}.{dname}.{kname}.{vname or 'd'}.{'amb' if amb else 'plain'}"
                            expr = (f"run({fn}, {kfn}, lambda: _pser({objs}, {kind!r})"
                                    + _opts(kopt, vopt, {"amb": "True"} if amb else {}) + ")")
                            _note_args(cid, dict(kopt, **vopt))
                            yield emit(cid, expr, setup, group)
        if full:
            dname = ARG_DATA["polars"]
            kind, objs = POLARS_DATA[dname]
            for sp, fn, kname, kfn, vname, opts in arg_cross("polars"):
                cid = f"VR.polars-{version}.{sp}.{dname}.{kname}.{vname}.plain"
                expr = f"run({fn}, {kfn}, lambda: _pser({objs}, {kind!r})" + _opts(opts) + ")"
                _note_args(cid, opts, vname.split("-", 1)[1])
                yield emit(cid, expr, setup, f"polars-{version}-{sp}")
