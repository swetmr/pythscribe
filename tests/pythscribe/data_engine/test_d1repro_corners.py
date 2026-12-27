"""Generated controls for three observation corners of the reproducibility record writer (d1repro/d1_canon,
d1repro/d1_cdata): every row of each generated case space must give distinct records to distinct inputs, or
refuse one of them as `unobservable`; it must never accept two distinct inputs as one record.

- Arrow C strings: a name (or a timestamp zone, the other C string of a schema) holding a NUL at its start, middle
  or end x the twin that differs only after the NUL x container (list, large list, fixed-size list, struct, map
  key, map item, dictionary of struct, extension over a struct, timestamp zone) x nesting depth 1..3 x the NUL
  level (innermost, outermost) x access path (a pyarrow type, a pandas ArrowDtype, a pandas Arrow-backed Series,
  the Arrow store reader, a foreign C schema producer, a polars Series). Twins
  without a NUL must stay accepted and distinct (the fix may not refuse everything).
- numpy dtype metadata: float bit patterns that differ only in NaN sign or payload (built with struct) x the
  position in the metadata x dtype kind x access path x observation order (the dtype cache is warm for the second
  observation); and objects whose `__repr__` / `__str__` / `__eq__` / `__hash__` / `__format__` count their calls,
  at every position: refused, and no hook ever runs.
- exception slots: a slot re-declared by a subclass (chains of depth 2 and 3, with and without a gap, two classes
  of one name, a builtin field re-declared, a BaseException field spelling, a `__dict__` entry of the same name, an unset slot) x the
  descriptor whose value differs x payload pairs (int, signed zero, signed NaN, set vs unset) x access path (the
  root, a cause, an argument of another exception).

Each generator returns its rows; the tests assert that no row failed. Red lines name the control.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from conftest import gate_import

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "d1repro"))
pa = gate_import("pyarrow")
pd = gate_import("pandas")
pl = gate_import("polars")
np = gate_import("numpy")

import d1_canon as C  # noqa: E402
import d1_schema as S  # noqa: E402


def _red(name: str) -> str:
    return "RED[" + name + "]"  # (built, so the marker is printed only by the assertion that fires)


def _accepted(rec) -> tuple[bool, str]:
    """(accepted, canonical bytes): accepted means valid and holding no unobservable part (a store node, which is
    not a value, is validated as a store)."""
    unobs = C.take_unobservable()
    if rec.get("k") == "store.arrow":
        ctx = S.Ctx()
        probs, inner = S.problems(S.Node("store.arrow"), rec, "store", ctx), ctx.unobs
    else:
        probs, inner = S.value_problems(rec)
    return (not probs and not inner and not unobs), C.dump(rec)


class _Record:
    """A path that yields a record itself (a reader called directly), not a value to observe."""

    def __init__(self, read, obj):
        self.read, self.obj = read, obj


class _NativeEntered(BaseException):
    """Raised by the export spy instead of entering polars' native exporter for a NUL-bearing row."""


NATIVE = (False, "native export entered")
SIBLING = "ok"  # the generator's NUL-free sibling column (`polars.DataFrame.second`): exported for real
_BLOCK = [False]  # set by the generator while it observes a row whose names hold a NUL (the generator's own truth)
_ENTERED: list = []


class _native_spy:
    """polars' Series export entries replaced by a spy for the duration of a generator: on a row the GENERATOR
    marked as holding a NUL (every column of it but the generator's NUL-free sibling), the spy records the call and raises `_NativeEntered` instead of calling the native
    exporter (which aborts the process on such a name: polars-arrow `ffi/stream.rs:get_schema`), so the control and
    its plant both finish on every host; on any other row it calls the real export."""

    NAMES = ("__arrow_c_stream__", "__arrow_c_schema__")

    def __enter__(self):
        self.real = {n: pl.Series.__dict__[n] for n in self.NAMES if n in pl.Series.__dict__}
        for n, f in self.real.items():
            def spy(obj, *a, _n=n, _f=f, **k):
                if _BLOCK[0] and not (type(obj) is pl.Series and obj.name == SIBLING):
                    _ENTERED.append(_n)
                    raise _NativeEntered(_n)
                return _f(obj, *a, **k)
            setattr(pl.Series, n, spy)
        return self

    def __exit__(self, *exc):
        for n, f in self.real.items():
            setattr(pl.Series, n, f)
        _BLOCK[0] = False
        return False


def _observe(make, nul_row=False):
    C.take_unobservable()
    try:
        v = make()
    except Exception:
        return None
    _BLOCK[0] = nul_row
    try:
        return _observe_value(v)
    except _NativeEntered:
        C.take_unobservable()
        return NATIVE
    finally:
        _BLOCK[0] = False


def _observe_value(v):
    if type(v) is _Record:
        try:
            return _accepted(v.read(v.obj))
        except C._Unobs as u:
            return _accepted(S.make("unobservable", type=S.text(str(u))))
    return _accepted(C.observe(v))


# ------------------------------------------------------------------------------------------- Arrow C strings
NUL_TWINS = {"start": ("\x00x", "\x00y"), "middle": ("a\x00x", "a\x00y"), "end": ("a\x00", "a"),
             "end_twice": ("a\x00", "a\x00\x00")}
TZ_TWINS = {"start": ("\x00x", "\x00y"), "middle": ("UTC\x00x", "UTC\x00y"), "end": ("UTC\x00", "UTC"),
            "end_twice": ("UTC\x00", "UTC\x00\x00")}
PLAIN_TWINS = ("a", "b")
PLAIN_TZ = ("UTC", "+01:00")
CONTAINERS = ("list", "large_list", "fixed_size_list", "struct", "map_key", "map_item", "dictionary", "extension",
              "timestamp_tz")
OUTERMOST_ONLY = ("dictionary", "extension")  # (their inner levels are structs)
DEPTHS = (1, 2, 3)


def _wrap(kind: str, inner, name: str):
    if kind == "list":
        return pa.list_(pa.field(name, inner))
    if kind == "large_list":
        return pa.large_list(pa.field(name, inner))
    if kind == "fixed_size_list":
        return pa.list_(pa.field(name, inner), 2)
    if kind == "struct":
        return pa.struct([pa.field(name, inner), pa.field("z", pa.int8())])
    if kind == "map_key":
        return pa.map_(pa.field(name, pa.string(), nullable=False), pa.field("v", inner))
    if kind == "map_item":
        return pa.map_(pa.field("k", pa.string(), nullable=False), pa.field(name, inner))
    if kind == "dictionary":
        return pa.dictionary(pa.int8(), pa.struct([pa.field(name, inner)]))
    if kind == "extension":
        return pa.opaque(pa.struct([pa.field(name, inner)]), "t", "v")
    raise ValueError(kind)


def _arrow_type(kind: str, depth: int, level: str, name: str):
    """`depth` levels of `kind`; `name` at the innermost or outermost level, a plain name elsewhere. A timestamp
    zone sits at the leaf, wrapped in `depth - 1` lists."""
    if kind == "timestamp_tz":
        t = pa.timestamp("s", tz=name)
        for _ in range(depth - 1):
            t = pa.list_(t)
        return t
    t = pa.int64()
    for lvl in range(depth):
        hit = lvl == 0 if level == "inner" else lvl == depth - 1
        t = _wrap(kind if kind not in OUTERMOST_ONLY or lvl == depth - 1 else "struct", t, name if hit else "c")
    return t


def _pl_dtype(depth: int, level: str, name: str):
    t = pl.Int64
    for lvl in range(depth):
        hit = lvl == 0 if level == "inner" else lvl == depth - 1
        t = pl.Struct({name if hit else "c": t, "z": pl.Int8})
    return t


class _Foreign:
    """A C schema producer that is neither pyarrow nor polars (it hands on a pyarrow type's capsule)."""

    def __init__(self, t):
        self.t = t

    def __arrow_c_schema__(self):
        return self.t.__arrow_c_schema__()


ARROW_PATHS = {
    "pyarrow.type": lambda t: t,
    "pandas.ArrowDtype": lambda t: pd.ArrowDtype(t),
    "pandas.Series": lambda t: pd.Series(pd.arrays.ArrowExtensionArray(pa.chunked_array([pa.nulls(2, t)]))),
    "arrow.store": lambda t: _Record(C._arrow_store, pa.chunked_array([pa.nulls(2, t)])),
    "foreign.schema": lambda t: _Record(C._arrow_schema, _Foreign(t)),
}


def arrow_rows() -> list[dict]:
    rows = []
    for kind in CONTAINERS:
        twins = TZ_TWINS if kind == "timestamp_tz" else NUL_TWINS
        plain = PLAIN_TZ if kind == "timestamp_tz" else PLAIN_TWINS
        for depth in DEPTHS:
            for level in (("inner",) if depth == 1 or kind == "timestamp_tz" else ("inner", "outer")):
                cases = [(pos, a, b, True) for pos, (a, b) in twins.items()] + [("plain", *plain, False)]
                for pos, a, b, nul in cases:
                    paths = dict(ARROW_PATHS)
                    if kind == "struct":
                        paths["polars.Series"] = None
                    for path, make in paths.items():
                        if make is None:
                            mk = (lambda n: (lambda: pl.Series("s", [None], dtype=_pl_dtype(depth, level, n))))
                        else:
                            mk = (lambda n: (lambda: make(_arrow_type(kind, depth, level, n))))
                        pnul = nul and make is None
                        rows.append({"kind": kind, "depth": depth, "level": level, "pos": pos, "path": path,
                                     "nul": nul, "a": _observe(mk(a), pnul and "\x00" in a),
                                     "b": _observe(mk(b), pnul and "\x00" in b)})
    return rows


# Refused whatever the names: pyarrow's C importer names a map's key and item fields `key` / `value`, so a pandas
# ArrowDtype over a map with other names does not rebuild to a dtype that describes itself identically (admission).
# A producer with no schema of its own to compare with is refused.
PLAIN_REFUSED = {(k, p) for k in ("map_key", "map_item") for p in ("pandas.ArrowDtype", "pandas.Series")} | \
    {(k, "foreign.schema") for k in CONTAINERS}
# The record grammar names pandas' public dtype classes as pandas 3 does (`ArrowDtype.__module__ == "pandas"`); pandas
# 2.2 (the PyFlink / Databricks floor) reports `pandas.core.dtypes.dtypes.ArrowDtype`, a class the grammar has no row
# for, so both pandas paths are refused there (an `unobservable` record, fail-closed) whatever the names.
if C.type_name(pd.ArrowDtype) not in S.PD_DTYPES:
    PLAIN_REFUSED |= {(k, p) for k in CONTAINERS for p in ("pandas.ArrowDtype", "pandas.Series")}


def arrow_failures(rows) -> tuple[list, list]:
    """(merged: NUL twins accepted as one record, refused_plain: plain twins not accepted distinctly, or a pinned
    refusal that no longer holds)."""
    merged, refused = [], []
    for r in rows:
        a, b = r["a"], r["b"]
        both = bool(a and b and a[0] and b[0])
        if r["nul"]:
            if both and a[1] == b[1]:
                merged.append(r)
        elif (r["kind"], r["path"]) in PLAIN_REFUSED:
            if a is None or a[0] or b is None or b[0]:
                refused.append(r)
        elif not (both and a[1] != b[1]):
            refused.append(r)
    return merged, refused


def _subfields(f, at=()):
    """(path, field node) of every field of a C field tree, the dictionary field included."""
    yield at, f
    for i, c in enumerate(f["children"]):
        yield from _subfields(c, at + (i,))
    if f["dictionary"]["k"] == "arrow.field":
        yield from _subfields(f["dictionary"], at + ("d",))


def _at(f, at):
    for i in at:
        f = f["dictionary"] if i == "d" else f["children"][i]
    return f


def _drifts(field) -> list:
    """Every one-member drift of a C field tree a producer could hand over: a child dropped or repeated, a child
    name or a timestamp zone lengthened by one byte, at every depth."""
    import copy

    out = []
    for at, f in _subfields(field):
        edits = []
        if f["children"]:
            edits += [("child_dropped", lambda g: g["children"].pop()),
                      ("child_repeated", lambda g: g["children"].append(copy.deepcopy(g["children"][-1])))]
            edits += [(f"name_{i}_lengthened", lambda g, i=i: g["children"][i].update(
                name=S.hexlp(S.unhexlp(g["children"][i]["name"]) + b"x"))) for i in range(len(f["children"]))]
        if S.untext(f["format"]).startswith("ts"):
            edits.append(("zone_lengthened", lambda g: g.update(format=S.text(S.untext(g["format"]) + "x"))))
        for what, edit in edits:
            g = copy.deepcopy(field)
            node = _at(g, at)
            edit(node)
            node["n_children"] = len(node["children"])
            out.append((at, what, g))
    return out


def drift_rows() -> list[dict]:
    """The comparison with the producer's own type refuses every drift of the C tree (pyarrow producers)."""
    import d1_cdata as X

    rows = []
    for kind in CONTAINERS:
        plain = PLAIN_TZ if kind == "timestamp_tz" else PLAIN_TWINS
        for depth in DEPTHS:
            for level in (("inner",) if depth == 1 or kind == "timestamp_tz" else ("inner", "outer")):
                t = _arrow_type(kind, depth, level, plain[0])
                for producer in (t, pa.chunked_array([pa.nulls(1, t)])):
                    for at, what, g in _drifts(X.read_schema(t)):
                        try:
                            X._check_strings(producer, g)
                            refused = False
                        except S.Unsupported:
                            refused = True
                        rows.append({"kind": kind, "depth": depth, "level": level, "at": at, "what": what,
                                     "producer": type(producer).__name__, "refused": refused})
    return rows


def _label(r) -> str:
    return f"{r['kind']}/d{r['depth']}/{r['level']}/{r['pos']}/{r['path']}"


# polars: every place a name sits (the column name, a struct field at depth 1..3 innermost or outermost, a struct
# under a List / an Array) x the NUL twins x the container the column is observed in
def _pl_named(where: str, depth: int, level: str, n: str):
    """(column name, dtype) with `n` at `where`."""
    if where == "column":
        return n, pl.Int64
    if where == "struct":
        return "s", _pl_dtype(depth, level, n)
    inner = pl.Struct({n: pl.Int8, "z": pl.Int8})
    return "s", (pl.List(inner) if where == "list_struct" else pl.Array(inner, 2))


PL_WHERE = ("column", "struct", "list_struct", "array_struct")
PL_PATHS = {"polars.Series": lambda s: s, "polars.DataFrame": lambda s: pl.DataFrame([s]),
            "polars.DataFrame.second": lambda s: pl.DataFrame([pl.Series(SIBLING, [1]), s])}


def polars_rows() -> list[dict]:
    rows = []
    for where in PL_WHERE:
        for depth in (DEPTHS if where == "struct" else (1,)):
            for level in (("inner", "outer") if depth > 1 else ("inner",)):
                cases = [(pos, a, b, True) for pos, (a, b) in NUL_TWINS.items()] + [("plain", *PLAIN_TWINS, False)]
                for pos, a, b, nul in cases:
                    for path, wrap in PL_PATHS.items():
                        def mk(n, where=where, depth=depth, level=level, wrap=wrap):
                            name, dt = _pl_named(where, depth, level, n)
                            return lambda: wrap(pl.Series(name, [None], dtype=dt))
                        rows.append({"kind": where, "depth": depth, "level": level, "pos": pos, "path": path,
                                     "nul": nul, "a": _observe(mk(a), "\x00" in a), "b": _observe(mk(b), "\x00" in b),
                                     "a_nul": "\x00" in a, "b_nul": "\x00" in b})
    return rows


def _unobservable(x) -> bool:
    return x is not None and x is not NATIVE and not x[0] and '"k":"unobservable"' in x[1]


def polars_failures(rows) -> tuple[list, list, list]:
    """(native: a NUL row that entered polars' native export, not_refused: a NUL row whose NUL twin has no explicit
    `unobservable` record (or whose NUL-free twin, as in `a\\x00` / `a`, is not accepted), plain: a plain row not accepted distinctly)."""
    native = [r for r in rows if NATIVE in (r["a"], r["b"])]
    not_refused = [r for r in rows if r["nul"] and r not in native and not all(
        _unobservable(r[t]) if r[t + "_nul"] else bool(r[t] and r[t][0]) for t in ("a", "b"))]
    plain = [r for r in rows if not r["nul"] and not (r["a"] and r["b"] and r["a"][0] and r["b"][0]
                                                     and r["a"][1] != r["b"][1])]
    return native, not_refused, plain


def test_d1repro_polars_nul_names_refused_before_export():
    with _native_spy():
        rows = polars_rows()
    native, not_refused, plain = polars_failures(rows)
    nul_rows = sum(r["nul"] for r in rows)
    assert nul_rows >= 90, nul_rows
    assert not native, f"{_red('nul_before_native')} {len(native)} NUL rows entered polars' native export (it " \
                       "aborts the process on such a name): " + ", ".join(_label(r) for r in native[:12])
    assert not not_refused, f"{_red('nul_not_unobservable')} {len(not_refused)}/{nul_rows} polars NUL rows without " \
                            "an explicit unobservable record: " + ", ".join(_label(r) for r in not_refused[:12])
    assert not plain, f"{_red('polars_plain_refused')} {len(plain)} plain polars twins not accepted distinctly: " \
                      + ", ".join(_label(r) for r in plain[:12])


def test_d1repro_nul_child_names_generated():
    with _native_spy():
        rows = arrow_rows()
    merged, refused = arrow_failures(rows)
    nul_rows = sum(r["nul"] for r in rows)
    assert nul_rows >= 300, nul_rows
    native = [r for r in rows if NATIVE in (r["a"], r["b"])]
    assert not native, f"{_red('nul_before_native')} {len(native)} NUL rows entered polars' native export: " \
                       + ", ".join(_label(r) for r in native[:12])
    assert not merged, f"{_red('nul_child_names')} {len(merged)}/{nul_rows} NUL twins share one accepted record: " \
                       + ", ".join(_label(r) for r in merged[:12])
    assert not refused, f"{_red('nul_plain_refused')} {len(refused)} plain twins not accepted distinctly: " \
                        + ", ".join(_label(r) for r in refused[:12])
    drift = drift_rows()
    took = [r for r in drift if not r["refused"]]
    assert len(drift) >= 200 and not took, f"{_red('arrow_drift_accepted')} {len(took)}/{len(drift)} drifted C " \
        "trees accepted: " + ", ".join(f"{r['kind']}/d{r['depth']}/{r['level']}/{r['at']}/{r['what']}" for r in took[:10])


# ------------------------------------------------------------------------------------------- numpy dtype metadata
NAN_BITS = (0x7FF8000000000000, 0xFFF8000000000000, 0x7FF8000000000001, 0xFFF8000000000001, 0x7FF0000000000001,
            0x7FFFFFFFFFFFFFFF, 0xFFF00000DEAD0000, 0x7FF0000000000000, 0x0000000000000000, 0x8000000000000000)
META_POSITIONS = {
    "value": lambda v: {"m": v},
    "tuple": lambda v: {"m": (1.0, v)},
    "list": lambda v: {"m": [v]},
    "nested": lambda v: {"m": {"n": v}},
    "key": lambda v: {v: 1},
    "frozenset": lambda v: {"m": frozenset([v])},
}
DTYPE_KINDS = ("i8", "<f4", ">f8", "M8[ns]", "m8[s]", "U2", "S3", "?", "c16", "O")
DTYPE_PATHS = {"dtype": lambda dt: dt, "ndarray": lambda dt: np.zeros(1, dtype=dt)}


def _f(bits: int) -> float:
    return struct.unpack(">d", bits.to_bytes(8, "big"))[0]


def nan_rows() -> list[dict]:
    rows = []
    for kind in DTYPE_KINDS:
        for pos, wrap in META_POSITIONS.items():
            for path, make in DTYPE_PATHS.items():
                for order in ("forward", "reverse"):
                    bits = NAN_BITS if order == "forward" else NAN_BITS[::-1]
                    C._CACHE.clear()
                    obs = [_observe(lambda b=b: make(np.dtype(kind, metadata=wrap(_f(b))))) for b in bits]
                    rows.append({"kind": kind, "pos": pos, "path": path, "order": order, "bits": bits, "obs": obs})
    return rows


def nan_failures(rows) -> tuple[list, list]:
    """(merged: two distinct bit patterns accepted as one record, refused: a float payload not accepted)."""
    merged, refused = [], []
    for r in rows:
        seen: dict = {}
        for b, o in zip(r["bits"], r["obs"]):
            if not (o and o[0]):
                refused.append((r, b))
                continue
            if o[1] in seen:
                merged.append((r, seen[o[1]], b))
            seen.setdefault(o[1], b)
    return merged, refused


def test_d1repro_dtype_cache_nan_payload_generated():
    rows = nan_rows()
    merged, refused = nan_failures(rows)
    total = sum(len(r["bits"]) for r in rows)
    assert total >= 2000, total
    assert not merged, f"{_red('dtype_cache_nan_payload')} {len(merged)} metadata payload pairs merged: " + ", ".join(
        f"{r['kind']}/{r['pos']}/{r['path']}/{r['order']}:{a:016x}={b:016x}" for r, a, b in merged[:10])
    assert not refused, f"{len(refused)} float metadata payloads refused: " + ", ".join(
        f"{r['kind']}/{r['pos']}/{r['path']}:{b:016x}" for r, b in refused[:10])


CALLS: list = []


class _Hooks:
    def __repr__(self):
        CALLS.append("repr")
        return "hook"

    def __str__(self):
        CALLS.append("str")
        return "hook"

    def __format__(self, spec):
        CALLS.append("format")
        return "hook"

    def __eq__(self, other):
        CALLS.append("eq")
        return True

    def __ne__(self, other):
        CALLS.append("ne")
        return False

    def __hash__(self):
        CALLS.append("hash")
        return 1


class HookObj(_Hooks):
    pass


class HookStr(_Hooks, str):
    pass


class HookFloat(_Hooks, float):
    pass


class HookInt(_Hooks, int):
    pass


class HookTuple(_Hooks, tuple):
    pass


HOOKS = {"object": lambda: HookObj(), "str": lambda: HookStr("x"), "float_nan": lambda: HookFloat("nan"),
         "int": lambda: HookInt(3), "tuple": lambda: HookTuple((1,))}
HOOK_POSITIONS = dict(META_POSITIONS, beside_nan=lambda v: {"m": v, "n": float("nan")},
                      dict_value_of_tuple=lambda v: {"m": ({"q": v},)})


def hook_rows() -> list[dict]:
    rows = []
    for kind in DTYPE_KINDS:
        for hk, hmake in HOOKS.items():
            for pos, wrap in HOOK_POSITIONS.items():
                for path, make in DTYPE_PATHS.items():
                    C._CACHE.clear()
                    try:
                        v = make(np.dtype(kind, metadata=wrap(hmake())))
                    except Exception:
                        continue
                    CALLS.clear()  # (building the dict hashes a key: that is the caller's code, not the observer's)
                    obs = []
                    for _ in range(2):  # the second observation reads the warm cache
                        C.take_unobservable()
                        obs.append(_accepted(C.observe(v)))
                    rows.append({"kind": kind, "hook": hk, "pos": pos, "path": path, "calls": list(CALLS),
                                 "accepted": any(o[0] for o in obs)})
    return rows


def test_d1repro_dtype_cache_user_hooks_generated():
    rows = hook_rows()
    assert len(rows) >= 500, len(rows)
    ran = [r for r in rows if r["calls"]]
    assert not ran, f"{_red('dtype_cache_user_repr_hook')} {len(ran)}/{len(rows)} rows ran a metadata hook: " + \
        ", ".join(f"{r['kind']}/{r['hook']}/{r['pos']}/{r['path']}:{r['calls'][:3]}" for r in ran[:10])
    acc = [r for r in rows if r["accepted"]]
    assert not acc, f"{len(acc)} rows accepted a metadata object with hooks: " + \
        ", ".join(f"{r['kind']}/{r['hook']}/{r['pos']}" for r in acc[:10])


# ------------------------------------------------------------------------------------------- exception slots
BASES = (Exception, OSError, KeyError)
NAN = float("nan")
UNSET = object()
PAYLOADS = {"int": (1, 2), "zero_sign": (0.0, -0.0), "nan_sign": (NAN, -NAN), "set_unset": ("x", UNSET),
            "none_unset": (None, UNSET)}


def _names_for(base) -> list[str]:
    out = ["state", "args", "__cause__"]
    if base is OSError:
        out += ["errno", "winerror"]  # (a builtin field; OSError's MS_WINDOWS-only field)
    return out


# The member / getset tables of the builtin bases, from CPython 3.14's Objects/exceptions.c: OSError_members (errno,
# strerror, filename, filename2, and winerror under `#ifdef MS_WINDOWS`, a Py_T_OBJECT member: None when unset) and
# OSError_getset (characters_written); Exception, LookupError and KeyError add none. Checked against the host's own tables
# (`test_d1repro_builtin_field_tables_match_the_host`).
CPYTHON_FIELDS = {
    "OSError": {"posix": ("errno", "strerror", "filename", "filename2", "characters_written"),
                "windows": ("errno", "strerror", "filename", "filename2", "winerror", "characters_written")},
    "Exception": {"posix": (), "windows": ()},
    "KeyError": {"posix": (), "windows": ()},
    "LookupError": {"posix": (), "windows": ()},
}
HOST = "windows" if sys.platform == "win32" else "posix"


class _WinOSError(OSError):
    """A stand-in carrying a REAL member descriptor spelled `winerror` (the type of OSError's own members), so the
    Windows field table can be constructed on a host whose OSError has no such member."""
    __slots__ = ("winerror",)


_WIN_MEMBER = _WinOSError.__dict__["winerror"]
_REAL_MRO, _REAL_TYPE_DICT, _REAL_OBJCLASS = C._MRO, C._TYPE_DICT, C._OBJCLASS


class _View:
    """One platform's view of the exception classes, for the writer AND the oracle. A `constructed` view is the OTHER
    platform's, built on this host (so both platforms' views run on every host):

    * Windows on a POSIX host: the leaf classes derive from `_WinOSError` instead of OSError, and the writer's two
      type-introspection entry points (`d1_canon._MRO`, `d1_canon._TYPE_DICT`, `d1_canon._OBJCLASS`, read at call
      time) see `_WIN_MEMBER` in OSError's own dict, defined by OSError, and no `_WinOSError` on the MRO: the field table of Windows' OSError, by construction. The
      member is a `Py_T_OBJECT_EX` slot where Windows' is `Py_T_OBJECT`, so it is set to None at creation and an
      'unset' assignment stores None (what Windows reads). Not reproduced: `OSError_str`'s `[WinError n]` message
      (the message is not a field).
    * POSIX on a Windows host: OSError's own dict is seen without its `winerror` member (`Objects/exceptions.c`
      declares it under `#ifdef MS_WINDOWS` only): the field table of POSIX's OSError."""

    def __init__(self, platform: str, constructed: bool):
        self.platform, self.constructed = platform, constructed
        self.label = platform + (" (constructed)" if constructed else "")

    def base(self, b):
        return _WinOSError if self.constructed and self.platform == "windows" and b is OSError else b

    def mro(self, t):
        m = _REAL_MRO(t)
        return tuple(c for c in m if c is not _WinOSError) if self.constructed else m

    def dict(self, c):
        d = _REAL_TYPE_DICT(c)
        if self.constructed and c is OSError:
            d = dict(d, winerror=_WIN_MEMBER) if self.platform == "windows" else \
                {k: v for k, v in d.items() if k != "winerror"}
        return d

    def new(self, leaf):
        e = leaf()
        if self.constructed and isinstance(e, _WinOSError):
            _WIN_MEMBER.__set__(e, None)
        return e

    def objclass(self, d):
        return OSError if self.constructed and d is _WIN_MEMBER else _REAL_OBJCLASS(d)

    def __enter__(self):
        if self.constructed:
            C._MRO, C._TYPE_DICT, C._OBJCLASS = self.mro, self.dict, self.objclass
        return self

    def __exit__(self, *exc):
        C._MRO, C._TYPE_DICT, C._OBJCLASS = _REAL_MRO, _REAL_TYPE_DICT, _REAL_OBJCLASS
        return False


VIEWS = [_View(HOST, False)] + [_View(p, True) for p in ("posix", "windows") if p != HOST]


def _chain(view, base, name: str, shape: str) -> tuple[type, list]:
    """(the leaf class, the storage descriptors of `name` on the leaf's MRO in this view, in MRO order, each as
    (defining class, descriptor))."""
    base = view.base(base)
    ns = {"__module__": __name__}
    if shape == "AB":
        A = type("A", (base,), dict(ns, __slots__=(name,)))
        leaf = type("B", (A,), dict(ns, __slots__=(name,)))
    elif shape == "ABC":
        A = type("A", (base,), dict(ns, __slots__=(name,)))
        B = type("B", (A,), dict(ns, __slots__=(name,)))
        leaf = type("C", (B,), dict(ns, __slots__=(name,)))
    elif shape == "A_C":
        A = type("A", (base,), dict(ns, __slots__=(name,)))
        B = type("B", (A,), dict(ns, __slots__=()))
        leaf = type("C", (B,), dict(ns, __slots__=(name,)))
    elif shape == "A_dict":  # one slot, and an instance `__dict__` entry of the same spelling
        A = type("A", (base,), dict(ns, __slots__=(name,)))
        leaf = type("B", (A,), dict(ns))
    elif shape == "AB_dict":
        A = type("A", (base,), dict(ns, __slots__=(name,)))
        B = type("B", (A,), dict(ns, __slots__=(name,)))
        leaf = type("C", (B,), dict(ns))
    elif shape == "same_name":  # two classes of one qualified name on the MRO, each storing the spelling
        A = type("A", (base,), dict(ns, __slots__=(name,)))
        A2 = type("A", (A,), dict(ns, __slots__=(name,)))
        leaf = type("B", (A2,), dict(ns, __slots__=(name,)))
    elif shape == "builtin":  # the base's own builtin descriptor re-declared as a slot
        leaf = type("A", (base,), dict(ns, __slots__=(name,)))
    else:
        raise ValueError(shape)
    descs = [(c, view.dict(c)[name]) for c in view.mro(leaf) if name in view.dict(c) and
             type(view.dict(c)[name]) in C._DESCRIPTORS and c is not BaseException]
    return leaf, descs


SHAPES = ("AB", "ABC", "A_C", "A_dict", "AB_dict", "same_name", "builtin")
SLOT_PATHS = {"root": lambda e: e, "as_cause": lambda e: _cause(e), "in_args": lambda e: ValueError("w", e)}


def _cause(e):
    w = ValueError("w")
    w.__cause__ = e
    return w


def _set(view, d, e, v):
    if v is UNSET:
        if view.constructed and d is _WIN_MEMBER:
            d.__set__(e, None)  # (Windows' Py_T_OBJECT member: deleting it stores NULL, read as None)
            return
        try:
            d.__delete__(e)
        except AttributeError:
            pass
    else:
        d.__set__(e, v)


def _field_count(e, name: str) -> tuple:
    """(the number of fields recorded, the labels of the fields stored under `name`)."""
    C.take_unobservable()
    root = C.exc_obs(e)["nodes"][0]
    C.take_unobservable()
    keys = [(i, S.untext(k)) for (i, k), _ in root["fields"]]
    return root["n_fields"], sorted(x for x in keys if x[1] == name)


def _builtin(c) -> bool:
    import builtins

    return builtins.__dict__.get(c.__name__) is c


def _expected(view, e, name: str) -> tuple:
    """(the number of fields stored, the labels of the fields stored under `name`), derived WITHOUT the writer and
    without `getattr`, from the DEFINING descriptors: every class on the MRO (less BaseException / object) stores
    the slots its own `__slots__` declares (less `__dict__` / `__weakref__`; `typeobject.c:type_new_descriptors`:
    one member per slot, at its own offset) or, for a builtin class, the fields of its CPython table for the view's
    platform (`CPYTHON_FIELDS`); each is read by its OWN descriptor (`descrobject.c:member_get`). OSError's own
    `winerror`, read as None, is not recorded (the documented omission: the same error observes alike on every
    platform). Each field's key is (the MRO position of its defining class, its name)."""
    kept = []
    for i, c in enumerate(view.mro(type(e))):
        if c is BaseException or c is object:
            continue
        if _builtin(c):
            ks = CPYTHON_FIELDS[c.__name__][view.platform]
        else:
            sl = c.__dict__.get("__slots__", ())
            ks = [x for x in ((sl,) if type(sl) is str else sl) if x not in ("__dict__", "__weakref__")]
        for k in ks:
            try:
                v = view.dict(c)[k].__get__(e)
            except AttributeError:
                v = UNSET
            if not (c is OSError and k == "winerror" and v is None):
                kept.append((i, k))
    return len(kept), sorted(x for x in kept if x[1] == name)


def slot_rows() -> list[dict]:
    rows = []
    for view in VIEWS:
        with view:
            for base in BASES:
                for name in _names_for(base):
                    for shape in SHAPES:
                        if shape == "builtin" and not (base is OSError and name in ("errno", "winerror")):
                            continue
                        try:
                            leaf, descs = _chain(view, base, name, shape)
                        except TypeError:
                            continue
                        if len(descs) < (1 if shape in ("A_dict", "builtin") else 2):
                            continue
                        for vary in range(len(descs)):
                            for pk, (p1, p2) in PAYLOADS.items():
                                for others in ("fixed", "unset"):
                                    for path, wrap in SLOT_PATHS.items():
                                        recs, counts, reads = [], [], []
                                        for p in (p1, p2):
                                            e = view.new(leaf)
                                            for j, (_, d) in enumerate(descs):
                                                _set(view, d, e, p if j == vary else
                                                     ("fixed" if others == "fixed" else UNSET))
                                            if shape.endswith("dict"):
                                                e.__dict__[name] = "dict-entry"
                                            reads.append(tuple(_read(d, e) for _, d in descs))
                                            C.take_unobservable()
                                            recs.append(_accepted(C.observe(wrap(e))))
                                            if path == "root":
                                                counts.append((_field_count(e, name), _expected(view, e, name)))
                                        rows.append({"view": view.label, "base": base.__name__, "name": name,
                                                     "shape": shape, "vary": vary, "payload": pk, "others": others,
                                                     "path": path, "recs": recs, "counts": counts,
                                                     "distinct": reads[0] != reads[1],
                                                     "platform": view.platform,
                                                     # (OSError's OWN `winerror` member, real or constructed)
                                                     "win_member": any(c is OSError and name == "winerror"
                                                                       for c, _ in descs)})
    return rows


def _read(d, e):
    """What the descriptor itself reads (the oracle: a builtin `Py_T_OBJECT` member reads an unset slot as None)."""
    try:
        v = d.__get__(e)
    except AttributeError:
        return "unset"
    return (type(v).__name__, struct.pack(">d", v).hex() if type(v) is float else repr(v))


def slot_failures(rows) -> list:
    """Pairs the descriptors read differently, accepted as one graph."""
    return [r for r in rows if r["distinct"] and all(x[0] for x in r["recs"]) and r["recs"][0][1] == r["recs"][1][1]]


def _slot_label(r) -> str:
    return f"{r['view']}/{r['base']}/{r['name']}/{r['shape']}/vary{r['vary']}/{r['payload']}/{r['others']}/{r['path']}"


def test_d1repro_builtin_field_tables_match_the_host():
    """The CPython field tables the oracle uses equal the host's own member / getset tables (so the literal cannot
    drift from the interpreter that runs the control)."""
    for name, tables in CPYTHON_FIELDS.items():
        c = getattr(__import__("builtins"), name)
        host = {k for k, d in vars(c).items() if type(d) in C._DESCRIPTORS}
        assert host == set(tables[HOST]), f"{_red('builtin_field_table')} {name}: host {sorted(host)}, table " \
                                          f"{sorted(tables[HOST])}"
        # the other platform's table, checked on THIS host: `Objects/exceptions.c` differs between the two only by
        # OSError's `winerror` member (`#ifdef MS_WINDOWS`), so a field dropped from either table is RED on any host
        other = "posix" if HOST == "windows" else "windows"
        ifdef = {"winerror"} if name == "OSError" else set()
        assert set(tables[other]) ^ set(tables[HOST]) == ifdef, \
            f"{_red('builtin_field_table')} {name}: {other} {sorted(tables[other])} vs {HOST} {sorted(tables[HOST])}"


def test_d1repro_shadowed_slots_generated():
    rows = slot_rows()
    assert len(rows) >= 1000, len(rows)
    views = {r["view"] for r in rows}
    assert views == {v.label for v in VIEWS}, views
    # both platforms' views run on every host (one real, one constructed): the Windows view reaches OSError's own
    # `winerror` member in >= 100 rows and the POSIX view in none (it has no such member)
    win = {p: sum(r["win_member"] for r in rows if r["platform"] == p) for p in ("posix", "windows")}
    assert win["windows"] >= 100 and win["posix"] == 0 and all(
        any(r["platform"] == p and r["base"] == "OSError" for r in rows) for p in win), \
        f"{_red('windows_view')} rows reaching OSError's winerror member per platform view: {win}"
    bad = slot_failures(rows)
    assert not bad, f"{_red('shadowed_slot')} {len(bad)}/{len(rows)} exception pairs differing in one slot " \
                    "descriptor share one accepted graph: " + ", ".join(_slot_label(r) for r in bad[:10])
    counts = [r for r in rows if any(a != b for a, b in r["counts"])]
    assert not counts, f"{_red('slot_field_count')} {len(counts)} rows record another number of fields (or other " \
                       "labels) than the classes store: " + ", ".join(f"{_slot_label(r)}:{r['counts']}"
                                                                    for r in counts[:10])
    accepted = sum(all(x[0] for x in r["recs"]) for r in rows)
    assert accepted == len(rows), f"{_red('slot_unaccepted')} only {accepted}/{len(rows)} slot rows were accepted " \
                                  "(every slot is observable)"


def test_d1repro_polars_parameter_walk():
    """The pre-export guard walks every name-bearing polars dtype parameter: a Categories' name (or namespace) with a
    NUL is refused before the export, its NUL-free twin is not; a parameter of a kind the walk does not know is
    refused (it could hold a name the walk does not see)."""
    import d1_cdata as X

    for where in ("name", "namespace"):
        bad = {"name": "n", "namespace": "ns", where: "a\x00x"}
        s = pl.Series("c", ["v"], dtype=pl.Categorical(pl.Categories(**bad)))
        try:
            X._exportable(s)
            refused = False
        except S.Unsupported:
            refused = True
        assert refused, f"{_red('categories_names')} a Categories {where} holding a NUL passed the pre-export guard"
        X._exportable(pl.Series("c", ["v"], dtype=pl.Categorical(pl.Categories(**{**bad, where: "ax"}))))
    try:
        X._polars_strings(pl, object(), [])
        refused = False
    except S.Unsupported:
        refused = True
    assert refused, f"{_red('unknown_parameter')} a dtype parameter of an unknown kind was walked as name-free"


# --------------------------------------------------------------------------- #642: label injectivity
# The moved-descriptor witness: `A(Exception)` slots (state, x, y), `B(A)` re-declares `state`; the x / y member
# descriptors moved to class-dict keys spelled like the labels a spelling-derived key would generate
# (`__main__.A.state`, `__main__.A.state#1`), their own names deleted: under such a key y=1 and y=2 give EQUAL
# records. The family below uses every label form a spelling-derived or a structured key can produce as the moved
# keys, x inheritance shapes x which descriptor varies x which keys; every pair CPython distinguishes (the descriptors
# read differently) must give distinct accepted records.
def _label_forms(mod: str, qual: str, name: str, n_mro: int) -> list[str]:
    q = f"{mod}.{qual}.{name}"
    return [name, q] + [f"{q}#{i}" for i in range(n_mro)] + \
        [f"[{i}, {name!r}]" for i in range(n_mro)] + [f"{i}:{name}" for i in range(n_mro)] + [f"{i}\x00{name}" for i in (0, 1)]


def _collision_classes(shape: str):
    ns = {"__module__": "__main__"}
    if shape == "moved":
        A = type("A", (Exception,), dict(ns, __slots__=("state", "x", "y")))
        return A, type("B", (A,), dict(ns, __slots__=("state",)))
    if shape == "three":
        A = type("A", (Exception,), dict(ns, __slots__=("state", "x", "y")))
        B = type("B", (A,), dict(ns, __slots__=("state",)))
        return A, type("C", (B,), dict(ns, __slots__=("state",)))
    if shape == "same_qualname":
        A = type("A", (Exception,), dict(ns, __slots__=("state", "x", "y")))
        return A, type("A", (A,), dict(ns, __slots__=("state",)))
    if shape == "oserror":
        A = type("A", (OSError,), dict(ns, __slots__=("errno", "x", "y")))
        return A, type("B", (A,), dict(ns, __slots__=("errno",)))
    raise ValueError(shape)


COLLISION_SHAPES = ("moved", "three", "same_qualname", "oserror")


def collision_rows(limit_pairs: int | None = None) -> list[dict]:
    rows = []
    for shape in COLLISION_SHAPES:
        probe_A, probe_leaf = _collision_classes(shape)
        first = probe_A.__slots__[0]
        forms = _label_forms("__main__", "A", first, len(probe_leaf.__mro__)) + \
            _label_forms("__main__", probe_leaf.__qualname__, first, len(probe_leaf.__mro__))
        forms = list(dict.fromkeys(f for f in forms if f not in ("x", "y")))
        pairs = [(k1, k2) for k1 in forms for k2 in forms if k1 != k2][:limit_pairs]
        for (k1, k2), into in ((k, i) for k in pairs for i in ("defining", "leaf")):
            if k1 == first or k2 == first:  # (a moved key spelled like an own slot replaces that descriptor)
                continue
            A, leaf = _collision_classes(shape)
            dx, dy, da = A.__dict__["x"], A.__dict__["y"], A.__dict__[first]
            if into == "defining":  # x and y moved within A
                del A.x, A.y
                setattr(A, k1, dx)
                setattr(A, k2, dy)
            else:  # A's own `first` and y moved into the LEAF's dict (held by a class that does not define them)
                delattr(A, first)
                del A.y
                setattr(leaf, k1, da)
                setattr(leaf, k2, dy)
            ds = [c.__dict__[first] for c in leaf.__mro__ if first in c.__dict__ and type(c.__dict__[first]) is type(dx)]
            descs = list({id(d): d for d in [dx, dy, da] + ds}.values())
            for vary in range(len(descs)):
                recs, reads = [], []
                for p in (1, 2):
                    e = leaf()
                    for j, d in enumerate(descs):
                        d.__set__(e, p if j == vary else 10 + j)
                    reads.append(tuple(d.__get__(e) for d in descs))
                    C.take_unobservable()
                    recs.append(_accepted(C.observe(e)))
                rows.append({"shape": shape, "into": into, "k1": k1, "k2": k2, "vary": vary, "recs": recs,
                             "distinct": reads[0] != reads[1]})
    return rows


def test_d1repro_storage_moved_label_witness():
    """The moved-descriptor witness: distinct y values give distinct accepted records."""
    A = type("A", (Exception,), {"__module__": "__main__", "__slots__": ("state", "x", "y")})
    B = type("B", (A,), {"__module__": "__main__", "__slots__": ("state",)})
    dx, dy = A.__dict__["x"], A.__dict__["y"]
    del A.x, A.y
    setattr(A, "__main__.A.state", dx)
    setattr(A, "__main__.A.state#1", dy)
    recs = []
    for y in (1, 2):
        e = B()
        A.__dict__["state"].__set__(e, 10)
        B.__dict__["state"].__set__(e, 20)
        dx.__set__(e, 30)
        dy.__set__(e, y)
        C.take_unobservable()
        recs.append(_accepted(C.observe(e)))
    assert recs[0][0] and recs[1][0], f"{_red('moved_label_witness')} not accepted: {recs}"
    assert recs[0][1] != recs[1][1], f"{_red('moved_label_witness')} y=1 and y=2 give one accepted record"


def test_d1repro_storage_label_collision_family():
    rows = collision_rows()
    assert len(rows) >= 2000, len(rows)
    assert {r["shape"] for r in rows} == set(COLLISION_SHAPES) and {r["into"] for r in rows} == {"defining", "leaf"}
    unaccepted = [r for r in rows if not all(x[0] for x in r["recs"])]
    # (collisions among the accepted rows first: an unaccepted part of the family must not hide them)
    out = {id(r) for r in unaccepted}
    bad = [r for r in rows if id(r) not in out and r["distinct"] and r["recs"][0][1] == r["recs"][1][1]]
    assert not bad, f"{_red('label_collision')} {len(bad)}/{len(rows)} pairs differing in one descriptor share one " \
                    "accepted record: " + ", ".join(f"{r['shape']}/{r['into']}/{r['k1']!r}/{r['k2']!r}/vary{r['vary']}"
                                                    for r in bad[:5])
    assert not unaccepted, f"{_red('label_collision_unaccepted')} {len(unaccepted)} rows: " + \
        ", ".join(f"{r['shape']}/{r['into']}/{r['k1']!r}/{r['k2']!r}/vary{r['vary']}" for r in unaccepted[:5])


def test_d1repro_storage_storage_accounting():
    """Each storage is recorded once and only this instance's storage is recorded: an alias of a descriptor under a
    second key adds no field; a FOREIGN class's descriptor placed in the MRO is not read; a slot whose descriptor is
    deleted (its value reachable by no name) makes the record unobservable (the writer cannot tell y=1 from y=2)."""
    ns = {"__module__": "__main__"}
    A = type("A", (Exception,), dict(ns, __slots__=("x", "y")))
    e = A()
    A.__dict__["x"].__set__(e, 1)
    A.__dict__["y"].__set__(e, 2)
    C.take_unobservable()
    n0 = C.exc_obs(e)["nodes"][0]["n_fields"]
    A.alias = A.__dict__["x"]  # (one storage under two keys)
    Z = type("Z", (Exception,), dict(ns, __slots__=("z",)))
    A.foreign = Z.__dict__["z"]  # (not this instance's storage: descr_check refuses it)
    C.take_unobservable()
    try:
        n1, unobs = C.exc_obs(e)["nodes"][0]["n_fields"], C.take_unobservable()
    except Exception as x:  # noqa: BLE001 -- a foreign descriptor read is the defect
        n1, unobs = f"{type(x).__name__}: {x}", None
    assert not unobs and n1 == n0 == 2, \
        f"{_red('storage_alias')} an alias or a foreign descriptor changed the fields: {n0} -> {n1} ({unobs})"
    recs = []
    dy = A.__dict__["y"]
    del A.y
    for y in (1, 2):
        e = A()
        dy.__set__(e, y)
        C.take_unobservable()
        recs.append(_accepted(C.observe(e)))
    assert not recs[0][0] and not recs[1][0], f"{_red('hidden_storage')} a slot reachable by no name is accepted: {recs}"
