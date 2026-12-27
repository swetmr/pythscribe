"""The ONE recursive grammar of the reproducibility record: it is the writer's constructor AND the validator.

`GRAMMAR` maps every node kind to its fields and each field to a spec. The writer (d1_canon) builds every node
with `make(kind, **fields)`, which refuses a missing or an extra field; `problems(spec, value)` validates a record
against the same table. Nothing about the record is stated anywhere else.

Rules the specs enforce (so deletion, emptying, truncation and type change below ANY field boundary are structural
errors, with no per-field code):
- a node is an object `{"k": <kind>, <exactly the kind's fields>}`;
- there is no free-form leaf: a string is a constant of an enumeration (`OneOf`), a hex string whose byte length
  the grammar fixes (`Hex`), a bit string of a fixed length (`Bits`), or length-prefixed (`Text`: `<n>:<text>`,
  `HexLP`: `<n>:<hex>`); EVERY sequence has the length a count field or the dtype of the same record gives it
  (`Seq(spec, n)`; the module refuses to load with an uncounted one); an integer is an `int` and never a `bool`;
- nothing is optional: JSON `null` is never valid (an absent part is an explicit `py.none` node);
- a payload's shape is computed from the dtype node of the SAME record (`Dep`): a numpy array holds
  `prod(shape)` elements, each the hex of exactly `itemsize` bytes; an Arrow array follows its field's format
  string (`layout`: the Arrow C Data Interface's formats), layout by layout, recursively;
- a value the writer could not represent exactly is an `unobservable` node; `problems` collects them
  (`Ctx.unobs`) and the comparator refuses any cell that holds one.

- a member the inverse reads with a narrower contract than "any value" has that contract as its spec: a class
  name is one of `CLASSES` and its dtype's parameters are that class's parameter table (names, order, value
  specs); a numpy dtype is the named members of numpy's own reduce state, each with the value numpy writes for
  that type string (`np_state`); a name or a dictionary key is `HASHABLE`; a time zone is none or a reduced zone;
- an Arrow array (`arrow.array`) is a kind like any other; its specs are computed from the FIELD node in scope
  (the store's field, a parent field's child or dictionary), which the validation context carries (`Under`).

Cells and manifests are nodes too (`cell.*`, `manifest`, `pin`); a pin's value is written with the same value
nodes, and d1_policy gives every pin the shape its value must have.
This module imports no library: the comparator validates with the standard library alone.
"""
from __future__ import annotations

import decimal
import json
import posixpath
import re

FORMAT = "d1repro-manifest/5"
_HEXDIGITS = frozenset("0123456789abcdef")
_LP = re.compile(r"(0|[1-9][0-9]*):", re.S)


class Unsupported(Exception):
    """A type, layout or flag the grammar has no rule for (the writer records `unobservable`)."""


# ------------------------------------------------------------------------------------------- leaf encodings
def text(s: str) -> str:
    return f"{len(s)}:{s}"


def untext(t: str) -> str:
    return t.partition(":")[2]


def hexlp(b: bytes) -> str:
    return f"{len(b)}:{b.hex()}"


def unhexlp(t: str) -> bytes:
    return bytes.fromhex(t.partition(":")[2])


def _is_int(v) -> bool:
    return type(v) is int


# ------------------------------------------------------------------------------------------- specs
class Ctx:
    """Validation state: the unobservable type names met, the enclosing exception graphs' sizes / references, and
    the Arrow fields whose arrays are being validated."""

    def __init__(self):
        self.unobs: list[str] = []
        self.graphs: list[tuple[int, set]] = []
        self.fields: list[dict] = []  # the Arrow field nodes in scope (innermost last)


class Spec:
    def check(self, v, where: str, out: list, ctx: Ctx) -> None:
        raise NotImplementedError


def _prefix_free(names) -> bool:
    """No name is a proper prefix of another: a truncated name is never a name."""
    names = [x for x in names if type(x) is str]
    return not any(a != b and b.startswith(a) for a in names for b in names)


class OneOf(Spec):
    def __init__(self, *values):
        assert _prefix_free(values), values
        self.values = values

    def check(self, v, where, out, ctx):
        if not any(type(v) is type(x) and v == x for x in self.values):
            out.append(f"{where}: {v!r:.40} is not one of {list(self.values)!r:.80}")


class Bool(Spec):
    def check(self, v, where, out, ctx):
        if type(v) is not bool:
            out.append(f"{where}: not a bool ({type(v).__name__})")


class Int(Spec):
    def __init__(self, lo=None, hi=None):
        self.lo, self.hi = lo, hi

    def check(self, v, where, out, ctx):
        if not _is_int(v):
            out.append(f"{where}: not an int ({type(v).__name__})")
        elif (self.lo is not None and v < self.lo) or (self.hi is not None and v > self.hi):
            out.append(f"{where}: {v} outside [{self.lo}, {self.hi}]")


class Hex(Spec):
    """A lowercase hex string of exactly `nbytes` bytes."""

    def __init__(self, nbytes: int):
        self.nbytes = nbytes

    def check(self, v, where, out, ctx):
        if type(v) is not str or len(v) != 2 * self.nbytes or not set(v) <= _HEXDIGITS:
            out.append(f"{where}: not {self.nbytes} hex bytes ({v!r:.40})")


class Bits(Spec):
    def __init__(self, n: int):
        self.n = n

    def check(self, v, where, out, ctx):
        if type(v) is not str or len(v) != self.n or not set(v) <= {"0", "1"}:
            out.append(f"{where}: not {self.n} bits ({v!r:.40})")


class Text(Spec):
    """`<n>:<text>` with exactly n code points of text (at least `least`: a NAME is never empty)."""

    def __init__(self, least: int = 0):
        self.least = least

    def check(self, v, where, out, ctx):
        m = _LP.match(v) if type(v) is str else None
        if m is None or len(v) - m.end() != int(m.group(1)):
            out.append(f"{where}: not length-prefixed text ({v!r:.40})")
        elif int(m.group(1)) < self.least:
            out.append(f"{where}: an empty name")


class TextIn(Spec):
    """Length-prefixed text that is one of `values` (an enumeration whose members may be prefixes of each other:
    the length prefix makes a truncated member invalid)."""

    def __init__(self, *values: str):
        self.values = frozenset(values)

    def check(self, v, where, out, ctx):
        n0 = len(out)
        Text().check(v, where, out, ctx)
        if len(out) == n0 and untext(v) not in self.values:
            out.append(f"{where}: {untext(v)!r:.40} is not one of {sorted(self.values)!r:.80}")


class HexLP(Spec):
    """`<n>:<hex>` with exactly n bytes of lowercase hex."""

    def check(self, v, where, out, ctx):
        m = _LP.match(v) if type(v) is str else None
        if m is None or len(v) - m.end() != 2 * int(m.group(1)) or not set(v[m.end():]) <= _HEXDIGITS:
            out.append(f"{where}: not length-prefixed hex ({v!r:.40})")


class Seq(Spec):
    def __init__(self, spec: Spec, n: int):
        self.spec, self.n = spec, n

    def check(self, v, where, out, ctx):
        if type(v) is not list:
            out.append(f"{where}: not a list ({type(v).__name__})")
            return
        if len(v) != self.n:
            out.append(f"{where}: {len(v)} item(s), the record declares {self.n}")
        for i, x in enumerate(v):
            self.spec.check(x, f"{where}[{i}]", out, ctx)


class Tup(Spec):
    def __init__(self, *specs: Spec):
        self.specs = specs

    def check(self, v, where, out, ctx):
        if type(v) is not list or len(v) != len(self.specs):
            out.append(f"{where}: not a {len(self.specs)}-item list")
            return
        for i, (s, x) in enumerate(zip(self.specs, v)):
            s.check(x, f"{where}[{i}]", out, ctx)


class Dep:
    """A field whose spec is computed from the node's earlier fields (evaluated once they are valid); with
    `scoped`, also from the validation context (the Arrow field in scope)."""

    def __init__(self, fn, scoped: bool = False):
        self.fn, self.scoped = fn, scoped


class Node(Spec):
    """A node of one of `kinds` (None: any kind marked as a value)."""

    def __init__(self, *kinds: str):
        self.kinds = kinds

    def check(self, v, where, out, ctx):
        k = v.get("k") if type(v) is dict else None
        if type(k) is not str or k not in GRAMMAR:
            out.append(f"{where}: not a node ({type(v).__name__ if type(v) is not dict else 'k=' + repr(k)[:30]})")
            return
        allowed = self.kinds or VALUE_KINDS
        if k not in allowed and k != "unobservable":
            out.append(f"{where}: a {k} node where {sorted(allowed)!r:.90} is required")
            return
        if k == "unobservable" and self.kinds and "unobservable" not in self.kinds:
            out.append(f"{where}: unobservable where a {'/'.join(self.kinds)} node is required")
            return
        fields, check = GRAMMAR[k]
        missing, extra = [f for f in fields if f not in v], sorted(set(v) - set(fields) - {"k"})
        if missing:
            out.append(f"{where}: {k} is missing {missing}")
        if extra:
            out.append(f"{where}: {k} has unexpected {extra}")
        n0 = len(out)
        graph = k == "exc.graph"
        if graph:
            ctx.graphs.append((v.get("n") if _is_int(v.get("n")) else 0, set()))
        for f, spec in fields.items():
            if f not in v:
                continue
            if type(spec) is Dep:
                if len(out) > n0 or missing:
                    continue  # the fields it depends on are already reported
                spec = spec.fn(v, ctx) if spec.scoped else spec.fn(v)
            spec.check(v[f], f"{where}.{f}", out, ctx)
        if check is not None and len(out) == n0 and not missing and not extra:
            out.extend(f"{where}: {p}" for p in check(v, ctx))
        if graph:
            ctx.graphs.pop()


ANY = Node()
PY = ANY


class Alt(Spec):
    """Exactly what ONE of `specs` accepts (the first that does; otherwise the first one's problems)."""

    def __init__(self, *specs: Spec):
        self.specs = specs

    def check(self, v, where, out, ctx):
        first = None
        for s in self.specs:
            trial: list = []
            mark = len(ctx.unobs)
            s.check(v, where, trial, ctx)
            if not trial:
                return
            del ctx.unobs[mark:]
            first = first or trial
        out.extend(first)


class Where(Spec):
    """A node of `kinds` whose content also satisfies `pred` (`what` names the requirement)."""

    def __init__(self, what: str, pred, *kinds: str):
        self.what, self.pred, self.node = what, pred, Node(*kinds)

    def check(self, v, where, out, ctx):
        n0 = len(out)
        self.node.check(v, where, out, ctx)
        if len(out) == n0 and not self.pred(v):
            out.append(f"{where}: not {self.what}")


def PyStr(*values: str) -> Spec:
    """A `py.str` node: one of `values`, or (none given) any non-empty text."""
    if values:
        return Where(f"one of {sorted(values)!r:.60}", lambda v: untext(v["s"]) in values, "py.str")
    return Where("a non-empty str", lambda v: untext(v["s"]) != "", "py.str")


def PyInt(lo: int, hi: int) -> Spec:
    return Where(f"an int in [{lo}, {hi}]", lambda v: lo <= v["v"] <= hi, "py.int")


def PyList(item: Spec) -> Spec:
    """A `py.list` node whose every item satisfies `item`."""
    return Where("a list of the required items", lambda v: not any(problems(item, x) for x in v["items"]), "py.list")


# CPython: `tp_hash` is PyObject_HashNotImplemented for list / dict / set / bytearray; a tuple's and a frozenset's
# hash is computed from the members' (tuple_hash, frozenset_hash); the library containers below refuse `hash` too.
_UNHASHABLE = frozenset({"py.list", "py.dict", "py.set", "py.bytearray", "np.ndarray", "pd.series", "pd.frame",
                         "pd.index", "pd.rangeindex", "pl.series", "pl.frame"})


def _unhashable(v: dict) -> str | None:
    if v["k"] in _UNHASHABLE:
        return v["k"]
    if v["k"] in ("py.tuple", "py.frozenset"):
        for x in v["items"]:
            bad = _unhashable(x)
            if bad:
                return bad
    return None


class Hashable(Spec):
    """A value node the libraries can use as a name or a key (a VALID node of a hashable kind, to any depth)."""

    def check(self, v, where, out, ctx):
        n0 = len(out)
        ANY.check(v, where, out, ctx)
        if len(out) == n0 and _unhashable(v):
            out.append(f"{where}: a {_unhashable(v)} node where a hashable value is required")


HASHABLE = Hashable()


class Under(Spec):
    """An `arrow.array` node of `field` (validated with that field in scope), holding `n` slots when given."""

    def __init__(self, field: dict, n: int | None = None):
        self.field, self.n = field, n

    def check(self, v, where, out, ctx):
        n0 = len(out)
        ctx.fields.append(self.field)
        try:
            Node("arrow.array").check(v, where, out, ctx)
        finally:
            ctx.fields.pop()
        if len(out) == n0 and self.n is not None and v["n"] != self.n:
            out.append(f"{where}: {v['n']} element(s), its parent holds {self.n}")


# ------------------------------------------------------------------------------------------- Arrow layouts
# The Arrow C Data Interface's format strings -> (layout, byte width). The reader, the builder and the validator
# all read this table; a format outside it is Unsupported (the writer records `unobservable`).
_FIXED = {"c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "l": 8, "L": 8, "e": 2, "f": 4, "g": 8,
          "tdD": 4, "tdm": 8, "tts": 4, "ttm": 4, "ttu": 8, "ttn": 8, "tDs": 8, "tDm": 8, "tDu": 8, "tDn": 8,
          "tiM": 4, "tiD": 8, "tin": 16, "_pli128": 16, "_plu128": 16}
_OTHER = {"n": ("null", 0), "b": ("bool", 0), "z": ("varbin", 4), "u": ("varbin", 4), "Z": ("varbin", 8),
          "U": ("varbin", 8), "vz": ("view", 0), "vu": ("view", 0), "+l": ("list", 4), "+L": ("list", 8),
          "+s": ("struct", 0), "+m": ("list", 4)}
_TS = re.compile(r"ts[smun]:.*", re.S)
_DEC = re.compile(r"d:([1-9][0-9]*),(-?[0-9]+)(?:,(32|64|128|256))?")
_FSB = re.compile(r"w:([1-9][0-9]*)")
_FSL = re.compile(r"\+w:([1-9][0-9]*)")
INDEX_FORMATS = ("c", "C", "s", "S", "i", "I", "l", "L")


def layout(fmt: str) -> tuple[str, int]:
    """(layout, width): `fixed` (width bytes per element), `bool`, `null`, `varbin` (offset width), `view`,
    `list` (offset width), `fsl` (list size), `struct`."""
    if fmt in _FIXED:
        return "fixed", _FIXED[fmt]
    if fmt in _OTHER:
        return _OTHER[fmt]
    if _TS.fullmatch(fmt):
        return "fixed", 8
    m = _DEC.fullmatch(fmt)
    if m:
        return "fixed", int(m.group(3) or 128) // 8
    m = _FSB.fullmatch(fmt)
    if m:
        return "fixed", int(m.group(1))
    m = _FSL.fullmatch(fmt)
    if m:
        return "fsl", int(m.group(1))
    raise Unsupported(f"arrow format {fmt!r}")


def _field_check(v, ctx):
    try:
        kind, _ = layout(untext(v["format"]))
    except Unsupported as e:
        return [str(e)]
    out = []
    want = {"list": 1, "fsl": 1}.get(kind, None if kind == "struct" else 0)
    if want is not None and len(v["children"]) != want:
        out.append(f"{len(v['children'])} child field(s) for layout {kind}")
    if v["dictionary"]["k"] != "py.none" and untext(v["format"]) not in INDEX_FORMATS:
        out.append("a dictionary on a non-integer index format")
    # (the C Data Interface's flags: DICTIONARY_ORDERED means something on a dictionary-encoded field only,
    # MAP_KEYS_SORTED on a map only; an importer drops either elsewhere)
    if v["flags"] & 1 and v["dictionary"]["k"] == "py.none":
        out.append("flags: DICTIONARY_ORDERED on a field without a dictionary")
    if v["flags"] & 4 and untext(v["format"]) != "+m":
        out.append("flags: MAP_KEYS_SORTED on a field that is not a map")
    if untext(v["format"]) == "+m" and not out:  # (Arrow's map layout: a list of non-null {key, value} structs)
        entries = v["children"][0]
        if untext(entries["format"]) != "+s" or entries["n_children"] != 2 or entries["flags"] & 2 \
                or entries["children"][0]["flags"] & 2:
            out.append("a map whose entries are not a non-null struct of a non-null key and a value")
    return out


# An `arrow.array` node of the field in scope: `{n, valid, data, children, dictionary}`. `data` and `children`
# describe the VALID slots only (what sits under a null slot is not data): a fixed-width leaf's bytes, a boolean,
# variable bytes, a list's sizes; a list's child holds `sum(sizes)` elements, a fixed-size list's `size * valid`, a
# struct's children `valid` each; a dictionary-encoded field holds its indices and the whole dictionary array.
def _arr_layout(v, ctx):
    f = ctx.fields[-1]
    kind, w = layout(untext(f["format"]))
    return f, kind, w, v["valid"].count("1")


def _arr_data(v, ctx):
    _, kind, w, nv = _arr_layout(v, ctx)
    item = {"fixed": Hex(w), "bool": Bool(), "varbin": HexLP(), "view": HexLP(), "list": Int(0)}.get(kind)
    return Seq(Bool(), 0) if item is None else Seq(item, nv)  # (null, fsl, struct: no per-slot data)


def _arr_children(v, ctx):
    f, kind, w, nv = _arr_layout(v, ctx)
    kids = f["children"]
    sizes = [sum(v["data"])] if kind == "list" else [w * nv] if kind == "fsl" else [nv] * len(kids) \
        if kind == "struct" else []
    return Tup(*[Under(cf, cn) for cf, cn in zip(kids, sizes)])


def _arr_dictionary(v, ctx):
    d = ctx.fields[-1]["dictionary"]
    return Node("py.none") if d["k"] == "py.none" else Under(d)


def _arr_check(v, ctx):
    f, kind, _, nv = _arr_layout(v, ctx)
    if kind == "null" and nv:
        return ["valid: a null-typed array with valid slots"]
    if f["dictionary"]["k"] != "py.none":
        signed, top = untext(f["format"]).islower(), v["dictionary"]["n"]
        for j, h in enumerate(v["data"]):
            i = int.from_bytes(bytes.fromhex(h), "little", signed=signed)
            if not 0 <= i < top:
                return [f"data[{j}]: index {i} outside the dictionary of {top}"]
    return []


_ARRAY_FIELDS = {"n": Int(0), "valid": Dep(lambda v: Bits(v["n"])), "data": Dep(_arr_data, scoped=True),
                 "children": Dep(_arr_children, scoped=True), "dictionary": Dep(_arr_dictionary, scoped=True)}


# ------------------------------------------------------------------------------------------- numpy dtypes
_TYPESTR = re.compile(r"(?:([biufcmMSUV])(0|[1-9][0-9]*)|O[48]?)")
_NP_WIDTHS = {"b": (1,), "i": (1, 2, 4, 8), "u": (1, 2, 4, 8), "f": (2, 4, 8), "c": (8, 16), "m": (8,),
              "M": (8,)}


def np_layout(dtype: dict) -> tuple[str, int]:
    """("object", 0) or ("raw", itemsize) of a VALID np.dtype node (from its type string)."""
    m = _TYPESTR.fullmatch(untext(dtype["typestr"]))
    if m.group(1) is None:
        return "object", 0
    n = int(m.group(2))
    return "raw", 4 * n if m.group(1) == "U" else n


NP_UNITS = ("Y", "M", "W", "D", "h", "m", "s", "ms", "us", "ns", "ps", "fs", "as", "generic")


class NpTypestr(Spec):
    """Length-prefixed text that is a numpy type string of an existing width."""

    def check(self, v, where, out, ctx):
        n0 = len(out)
        Text().check(v, where, out, ctx)
        if len(out) > n0:
            return
        m = _TYPESTR.fullmatch(untext(v))
        if m is None:
            out.append(f"{where}: {untext(v)!r:.30} is not a numpy type string")
        elif m.group(1) in _NP_WIDTHS and int(m.group(2)) not in _NP_WIDTHS[m.group(1)]:
            out.append(f"{where}: type string {untext(v)!r} has no such width")


def np_state(typestr: str) -> dict:
    """The members numpy's reduce state holds for a dtype of this (valid) type string, by value
    (`arraydescr_reduce`: the element size and alignment are -1 unless the type is flexible; a byte order only
    where more than one byte is ordered; the flags of the object and unicode types)."""
    m = _TYPESTR.fullmatch(typestr)
    if m.group(1) is None:
        return {"byteorder": ("|",), "elsize": -1, "alignment": -1, "flags": 63}
    n = int(m.group(2))
    if m.group(1) in "SV":
        return {"byteorder": ("|",), "elsize": n, "alignment": 1, "flags": 0}
    if m.group(1) == "U":
        return {"byteorder": ("<", ">"), "elsize": 4 * n, "alignment": 4, "flags": 8}
    return {"byteorder": ("|",) if n == 1 else ("<", ">"), "elsize": -1, "alignment": -1, "flags": 0}


def _np_member(name):
    def spec(v):
        want = np_state(untext(v["typestr"]))[name]
        return OneOf(*want) if type(want) is tuple else OneOf(want)
    return Dep(spec)


_NP_DTYPE_FIELDS = {
    "typestr": NpTypestr(), "byteorder": _np_member("byteorder"), "elsize": _np_member("elsize"),
    "alignment": _np_member("alignment"), "flags": _np_member("flags"),
    # (a datetime / timedelta dtype always carries its unit; any other dtype carries user metadata or nothing)
    "metadata": Dep(lambda v: Node("np.dtmeta") if untext(v["typestr"])[0] in "mM" else Node("py.none", "py.dict")),
    "version": Dep(lambda v: OneOf(3 if v["metadata"]["k"] == "py.none" else 4)),
}


def _np_scalar_check(v, ctx):
    # (a numpy scalar's dtype is the type's own: it carries no user metadata, whatever array it was read from)
    m = v["dtype"]["metadata"]
    return [] if m["k"] == "py.none" or (m["k"] == "np.dtmeta" and m["user"]["k"] == "py.none") else [
        "a scalar whose dtype carries user metadata"]


def _prod(shape) -> int:
    n = 1
    for x in shape:
        n *= x
    return n


def _ndarray_data(v):
    kind, w = np_layout(v["dtype"])
    return Seq(ANY if kind == "object" else Hex(w), _prod(v["shape"]))


def _masked_data(v):
    kind, w = np_layout(v["dtype"])
    return Seq(Hex(w) if kind == "raw" else OneOf(), v["valid"].count("1"))


def _scalar_data(v):
    kind, w = np_layout(v["dtype"])
    return Hex(w) if kind == "raw" else OneOf()


# ------------------------------------------------------------------------------------------- node checks
def _sorted_unique(v, ctx):
    keys = [dump(x) for x in v["items"]]
    # (non-decreasing: two NaN objects of one bit pattern are two elements of a set and one canonical form)
    return [] if all(a <= b for a, b in zip(keys, keys[1:])) else ["items are not in canonical order"]


def _dict_unique(v, ctx):
    keys = [dump(x[0]) for x in v["items"]]
    return [] if len(set(keys)) == len(keys) else ["duplicate keys"]


# the stdlib value types observed through their own reduce protocol: type name -> the shape of its arguments
def _py_bytes(n):
    return lambda a: a.get("k") == "py.bytes" and a["h"].startswith(f"{n}:")


def _py_kind(*kinds):
    return lambda a: a.get("k") in kinds


def _py_int(lo: int, hi: int):
    return lambda a: a.get("k") == "py.int" and lo <= a["v"] <= hi


def _decimal_text(a) -> bool:
    """The text `Decimal.__reduce__` hands back is `str(self)` (Modules/_decimal/_decimal.c dec_reduce,
    Lib/_pydecimal.py Decimal.__str__): exactly the texts that are their own Decimal's `str` (no leading zero, a
    NaN payload without one, ...), under the default context's capitals."""
    if a.get("k") != "py.str":
        return False
    t = untext(a["s"])
    with decimal.localcontext(decimal.Context()):
        try:
            return str(decimal.Decimal(t)) == t
        except (decimal.InvalidOperation, ValueError):
            return False


def _zone_key(a) -> bool:
    """A ZoneInfo key (Lib/zoneinfo/_tzpath.py _validate_tzfile_path): a non-empty normalised relative path inside
    the time-zone directory; held to the POSIX spelling on every platform (a record is platform independent)."""
    if a.get("k") != "py.str":
        return False
    t = untext(a["s"])  # (the empty key: posixpath.normpath("") is ".")
    return "\\" not in t and "\0" not in t and not t.startswith("/") and posixpath.normpath(t) == t \
        and t != ".." and not t.startswith("../")


def _state_bytes(n: int, at: int, lo: int, hi: int):
    """A pickle state of `n` bytes whose byte `at` (its high bit, the fold, masked) is in [lo, hi]: the check the C
    constructors make before they read a state (Modules/_datetimemodule.c: date_new / datetime_new `MONTH_IS_SANE`,
    time_new `hour < 24`)."""
    def ok(a):
        if not _py_bytes(n)(a):
            return False
        b = unhexlp(a["h"])
        return lo <= (b[at] & (0x7F if n != 4 else 0xFF)) <= hi
    return ok


def _offset(a) -> bool:
    """A `datetime.timezone` offset: a timedelta strictly between -24 h and 24 h (Modules/_datetimemodule.c
    new_timezone)."""
    if not _reduced_is("datetime.timedelta")(a) or _reduced_check(a, None):
        return False
    d, sec, us = (x["v"] for x in a["args"]["items"])
    return d == 0 or (d == -1 and (sec, us) != (0, 0))


def _reduced_is(name):
    return lambda a: a.get("k") == "py.reduced" and untext(a["type"]) == name


ZONES = ("datetime.timezone", "zoneinfo.ZoneInfo")


def _tzinfo(a) -> bool:
    return a.get("k") == "unobservable" or (a.get("k") == "py.reduced" and untext(a["type"]) in ZONES)


# (the state `__reduce__` hands back, per type: Modules/_datetimemodule.c date_reduce / time_reduce /
# datetime_reduce / delta_reduce / timezone_getinitargs; a timedelta's members are normalised by delta_new /
# new_delta_ex: |days| <= 999999999, 0 <= seconds < 86400, 0 <= microseconds < 10**6)
REDUCED = {
    "datetime.datetime": ((_state_bytes(10, 2, 1, 12),), (_state_bytes(10, 2, 1, 12), _tzinfo)),
    "datetime.time": ((_state_bytes(6, 0, 0, 23),), (_state_bytes(6, 0, 0, 23), _tzinfo)),
    "datetime.date": ((_state_bytes(4, 2, 1, 12),),),
    "datetime.timedelta": ((_py_int(-999999999, 999999999), _py_int(0, 86399), _py_int(0, 999999)),),
    "datetime.timezone": ((_offset,), (_offset, _py_kind("py.str"))),
    "decimal.Decimal": ((_decimal_text,),),
    "zoneinfo.ZoneInfo": ((_zone_key,),),
}
_ZONE = Where("a reduced time zone", lambda v: untext(v["type"]) in ZONES, "py.reduced")
_TZ = Alt(Node("py.none", "unobservable"), _ZONE)


def _reduced_check(v, ctx):
    name, args = untext(v["type"]), v["args"]
    if name not in REDUCED:
        return [f"{name!r:.40} is not a reduced value type"]
    for shape in REDUCED[name]:
        if len(shape) == args["n"] and all(p(a) for p, a in zip(shape, args["items"])):
            return []
    return [f"arguments do not have the shape of {name}'s state"]


def length_of(node: dict) -> int | None:
    """The element count of a VALID 1-D store / array / index node (None when it has none: unobservable)."""
    k = node["k"]
    if k == "pd.array":
        return length_of(node["store"])
    if k == "pd.index":
        return length_of(node["array"])
    if k == "pd.rangeindex":
        a, b, st = node["start"], node["stop"], node["step"]  # (len(range(...)) of any int, no C ssize_t)
        return None if st == 0 else max(0, (b - a + st - (1 if st > 0 else -1)) // st)
    if k == "np.ndarray":
        return node["shape"][0] if node["ndim"] == 1 else None
    if k == "np.masked":
        return node["n"]
    if k == "store.arrow":
        return node["array"]["n"]
    if k == "pl.objects":
        return node["n"]
    if k == "pl.series":
        return length_of(node["store"])
    return None


def _store_arrow_check(v, ctx):
    # (an exported ARRAY's own field is nullable: pyarrow `ExportArray` exports the array's type as a nullable
    # field, polars exports a column's field nullable)
    return [] if v["field"]["flags"] & 2 else ["field: the field of an exported array is not nullable"]


def _pd_array_check(v, ctx):
    if length_of(v["store"]) is None:
        return ["its store is not one-dimensional"]
    # a numpy-backed array's dtype IS its store's (pandas reads it from the ndarray), metadata included
    own = v["dtype"] if v["dtype"]["k"] == "np.dtype" else v["dtype"]["params"][0][1] \
        if untext(v["dtype"]["cls"]) == "pandas.core.dtypes.dtypes.NumpyEADtype" else None
    if own is not None and dump(own) != dump(v["store"]["dtype"]):
        return ["its numpy dtype is not the dtype of its store"]
    if untext(v["dtype"].get("cls", "0:")) == "pandas.ArrowDtype":  # the dtype IS the store's Arrow type
        t, f = dict((untext(k), x) for k, x in v["dtype"]["params"])["pyarrow_dtype"], v["store"]["field"]
        if any(dump(t[m]) != dump(f[m]) for m in ("format", "flags", "children", "dictionary", "metadata")):
            return ["its ArrowDtype is not the type of its store"]
    return []


# ---- polars: the Arrow field polars exports for a dtype (polars-core `DataType::to_arrow`, the C Data export)
_PL_LEAF = {"Binary": "vz", "Boolean": "b", "Date": "tdD", "Float16": "e", "Float32": "f", "Float64": "g",
            "Int8": "c", "Int16": "s", "Int32": "i", "Int64": "l", "Int128": "_pli128", "Null": "n", "String": "vu",
            "Time": "ttn", "UInt8": "C", "UInt16": "S", "UInt32": "I", "UInt64": "L", "UInt128": "_plu128"}
_PL_PHYSICAL = {"UInt8": ("C", b"u8"), "UInt16": ("S", b"u16"), "UInt32": ("I", b"u32")}


def _lp_bytes(b: bytes) -> bytes:
    return str(len(b)).encode() + b";" + b


def pl_field_problems(dtype: dict, field: dict, array: dict, where: str = "store") -> list[str]:
    """Why `field` / `array` (valid arrow.field and arrow.array nodes) are not the Arrow form of a polars column
    of `dtype` (a valid pl.dtype node): the format string, the children (a list's is named `item`, a struct's
    carry the fields' names), and for a dictionary-backed dtype the index type, the metadata polars writes its
    categories into, and (an Enum) the dictionary itself, which is the categories."""
    cls, fmt = untext(dtype["cls"]), untext(field["format"])
    p = {untext(k): x for k, x in dtype["params"]}
    md = None if field["metadata"]["k"] == "py.none" else [[unhexlp(a), unhexlp(b)] for a, b in field["metadata"]["items"]]
    want_md, index = None, None
    if cls in _PL_LEAF:
        want = _PL_LEAF[cls]
    elif cls == "Datetime":
        tz = p["time_zone"]
        want = f"ts{untext(p['time_unit']['s'])[0]}:{'' if tz['k'] == 'py.none' else untext(tz['s'])}"
    elif cls == "Duration":
        want = "tD" + untext(p["time_unit"]["s"])[0]
    elif cls == "Decimal":
        want = f"d:{p['precision']['v']},{p['scale']['v']}"
    elif cls == "List":
        want = "+L"
    elif cls == "Array":
        want = f"+w:{p['size']['v']}"
    elif cls == "Struct":
        want = "+s"
    elif cls == "Enum":
        st = p["categories"]["store"]
        if st["k"] != "store.arrow" or untext(st["field"]["format"]) != "vu" or "0" in st["array"]["valid"]:
            return [f"{where}: an Enum whose categories are not a column of strings"]
        want, index = None, ("C", "S", "I")
        want_md = [[b"_PL_ENUM_VALUES2", b"".join(_lp_bytes(unhexlp(x)) for x in st["array"]["data"])]]
        if array["dictionary"]["data"] != st["array"]["data"] or "0" in array["dictionary"]["valid"]:
            return [f"{where}: an Enum whose dictionary is not its categories"]
    elif cls == "Categorical":
        c = p["categories"]
        phys = _PL_PHYSICAL.get(untext(c["physical"]["cls"]))
        if phys is None:
            return [f"{where}: categories whose physical type is not UInt8 / UInt16 / UInt32"]
        want, index = None, (phys[0],)
        # (polars exports a Categorical column's dictionary as the values the column USES, in the order of their
        # first use, so the indices of the valid slots count up from 0 with no gap)
        d, top = array["dictionary"], -1
        signed = fmt.islower()
        for h in array["data"]:
            i = int.from_bytes(bytes.fromhex(h), "little", signed=signed)
            if i > top + 1:
                return [f"{where}: a Categorical whose indices are not in order of first use"]
            top = max(top, i)
        if d["n"] != top + 1 or "0" in d["valid"] or len(set(d["data"])) != d["n"]:
            return [f"{where}: a Categorical whose dictionary is not the distinct values it uses"]
        want_md = [[b"_PL_CATEGORICAL2", _lp_bytes(untext(c["name"]["s"]).encode("utf-8", "surrogatepass"))
                    + _lp_bytes(untext(c["namespace"]["s"]).encode("utf-8", "surrogatepass")) + phys[1] + b";"]]
    else:
        return [f"{where}: no Arrow field is known for a polars {cls}"]
    out = []
    if index is not None:
        if fmt not in index or field["dictionary"]["k"] == "py.none" or untext(field["dictionary"]["format"]) != "vu":
            out.append(f"{where}: a polars {cls} is a dictionary of strings indexed by one of {index}, not {fmt!r}")
    elif fmt != want or field["dictionary"]["k"] != "py.none":
        out.append(f"{where}: format {fmt!r:.30} for a polars {cls} (its field is {want!r:.30})")
    if md != want_md:
        out.append(f"{where}: metadata {md!r:.60} for a polars {cls} (its field holds {want_md!r:.60})")
    # (polars exports every field nullable, an Enum's index field ordered, and its dictionary field plain)
    if field["flags"] != (3 if cls == "Enum" else 2) or (index is not None and field["dictionary"]["flags"] != 2):
        out.append(f"{where}: flags {field['flags']} for a polars {cls}")
    if out:
        return out
    if cls in ("List", "Array"):
        if unhexlp(field["children"][0]["name"]) != b"item":
            return [f"{where}: the child of a polars {cls} is not named `item`"]
        return pl_field_problems(p["inner"], field["children"][0], array["children"][0], where + ".children[0]")
    if cls == "Struct":
        fields = p["fields"]["items"]
        if len(fields) != field["n_children"]:
            return [f"{where}: {field['n_children']} child field(s) for a Struct of {len(fields)}"]
        for i, (fl, cf) in enumerate(zip(fields, field["children"])):
            if untext(fl["name"]).encode("utf-8", "surrogatepass") != unhexlp(cf["name"]):
                return [f"{where}.children[{i}]: its name is not the Struct field's"]
            out += pl_field_problems(fl["dtype"], cf, array["children"][i], f"{where}.children[{i}]")
    return out


def _pl_series_check(v, ctx):
    if v["store"]["k"] != "store.arrow":
        return []
    if unhexlp(v["store"]["field"]["name"]) != untext(v["name"]).encode("utf-8", "surrogatepass"):
        return ["store: the field of a polars column does not carry the column's name"]
    return pl_field_problems(v["dtype"], v["store"]["field"], v["store"]["array"])


def _pl_dtype_check(v, ctx):
    if untext(v["cls"]) != "Array":
        return []
    p = {untext(k): x for k, x in v["params"]}
    inner = p["inner"]
    rest = dict((untext(k), x) for k, x in inner["params"])["shape"]["items"] if untext(inner["cls"]) == "Array" else []
    if [x["v"] for x in p["shape"]["items"]] != [p["size"]["v"]] + [x["v"] for x in rest]:
        return ["an Array whose shape is not its size followed by its inner type's shape"]
    return []


def _pl_categories_check(v, ctx):
    # (polars: the global categories have no name, no namespace and the UInt32 physical type)
    if untext(v["name"]["s"]) == "" and (untext(v["namespace"]["s"]) != "" or untext(v["physical"]["cls"]) != "UInt32"):
        return ["unnamed categories with a namespace or a physical type of their own"]
    return [] if untext(v["physical"]["cls"]) in _PL_PHYSICAL else ["a physical type that is not UInt8 / UInt16 / UInt32"]


def _series_check(v, ctx):
    a, b = length_of(v["index"]), length_of(v["array"])
    return [] if a == b else [f"{b} value(s) for an index of {a}"]


def _frame_check(v, ctx):
    rows = length_of(v["index"])
    return [f"data[{i}]: {length_of(c)} row(s) for an index of {rows}" for i, c in enumerate(v["data"])
            if length_of(c) != rows]


def _pl_frame_check(v, ctx):
    lens = {length_of(c) for c in v["columns"]}
    return [] if len(lens) <= 1 else [f"columns of different lengths {sorted(lens)}"]


def _ref_check(v, ctx):
    if not ctx.graphs:
        return ["an exception reference outside an exception graph"]
    n, refs = ctx.graphs[-1]
    if v["i"] >= n:
        return [f"reference to node {v['i']} of a graph of {n}"]
    refs.add(v["i"])
    return []


def _exc_node_check(v, ctx):
    out = []
    keys = [(p[0][0], untext(p[0][1])) for p in v["fields"]]  # (#642: [MRO position of the defining class, name])
    if keys != sorted(set(keys)):
        out.append("fields are not sorted and unique")
    return out


def _graph_check(v, ctx):
    n, refs = ctx.graphs[-1]
    orphans = sorted(set(range(1, n)) - refs)
    return [f"node(s) {orphans[:5]} are referenced by no node"] if orphans else []


def _range_check(v, ctx):
    return ["a zero step"] if v["step"] == 0 else []


def _unobs_check(v, ctx):
    ctx.unobs.append(untext(v["type"]))
    return []


def _manifest_check(v, ctx):
    names = [untext(p["name"]) for p in v["pins"]]
    out = []
    if names != sorted(set(names)):
        out.append("pins are not sorted by name and unique")
    oc = [untext(o[0]) for o in v["outcomes"]]
    if oc != sorted(set(oc)):
        out.append("outcomes are not sorted and unique")
    return out


# ------------------------------------------------------------------------------------------- class tables
# The classes the record can name, each with what its node must hold. A class outside a table has no record (the
# writer refuses it: unobservable). `test_d1repro_class_tables_match_the_libraries` checks every row against the
# installed libraries (the parameter names and their order are the class's own: pandas' `_metadata`, polars'
# instance attributes sorted by name).
_NAN = {"k": "py.float", "bits": "7ff8000000000000"}  # (`np.nan`, pandas' other missing-value marker for strings)
_MASKED = ("Boolean", "Float32", "Float64", "Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64")
PD_DTYPES: dict[str, dict] = {
    **{f"pandas.{c}Dtype": {} for c in _MASKED},
    "pandas.ArrowDtype": {"storage": PyStr("pyarrow"), "pyarrow_dtype": Node("arrow.field")},
    "pandas.StringDtype": {"storage": PyStr("python", "pyarrow"),
                           "_na_value": Alt(Node("pd.NA"), Where("NaN", lambda v: v == _NAN, "py.float"))},
    "pandas.DatetimeTZDtype": {"unit": PyStr("s", "ms", "us", "ns"), "tz": _ZONE},
    "pandas.CategoricalDtype": {"categories": Node("pd.index", "pd.rangeindex"),
                                "ordered": Node("py.bool")},
    "pandas.core.dtypes.dtypes.NumpyEADtype": {"_dtype": Node("np.dtype")},
}
# array class -> (the kinds of its dtype node, the kind of its store, the Index class pandas builds over it)
PD_ARRAYS: dict[str, tuple] = {
    "pandas.Categorical": (("pd.dtype",), "np.ndarray", "pandas.CategoricalIndex"),
    "pandas.arrays.StringArray": (("pd.dtype",), "np.ndarray", "pandas.Index"),
    "pandas.arrays.BooleanArray": (("pd.dtype",), "np.masked", "pandas.Index"),
    "pandas.arrays.IntegerArray": (("pd.dtype",), "np.masked", "pandas.Index"),
    "pandas.arrays.FloatingArray": (("pd.dtype",), "np.masked", "pandas.Index"),
    "pandas.arrays.DatetimeArray": (("np.dtype", "pd.dtype"), "np.ndarray", "pandas.DatetimeIndex"),
    "pandas.arrays.TimedeltaArray": (("np.dtype",), "np.ndarray", "pandas.TimedeltaIndex"),
    "pandas.arrays.ArrowStringArray": (("pd.dtype",), "store.arrow", "pandas.Index"),
    "pandas.arrays.ArrowExtensionArray": (("pd.dtype",), "store.arrow", "pandas.Index"),
    "pandas.arrays.NumpyExtensionArray": (("pd.dtype",), "np.ndarray", "pandas.Index"),
}
_PL_UNIT = PyStr("ms", "us", "ns")
PL_DTYPES: dict[str, dict] = {
    **{c: {} for c in ("Binary", "Boolean", "Date", "Float16", "Float32", "Float64", "Int8", "Int16", "Int32",
                       "Int64", "Int128", "Null", "Object", "String", "Time", "UInt8", "UInt16", "UInt32", "UInt64",
                       "UInt128")},
    "Array": {"inner": Node("pl.dtype"),
              "shape": Where("a tuple of sizes", lambda v: v["n"] >= 1 and not any(problems(PyInt(0, 2 ** 63 - 1), x)
                                                                                    for x in v["items"]), "py.tuple"),
              "size": PyInt(0, 2 ** 63 - 1)},
    "Categorical": {"categories": Node("pl.categories")},
    "Datetime": {"time_unit": _PL_UNIT, "time_zone": Alt(Node("py.none"), PyStr())},
    "Decimal": {"precision": PyInt(1, 38), "scale": PyInt(0, 38)},
    "Duration": {"time_unit": _PL_UNIT},
    "Enum": {"categories": Node("pl.series")},
    "List": {"inner": Node("pl.dtype")},
    "Struct": {"fields": PyList(Node("pl.field"))},
}
CLASSES = {"pd.dtype": PD_DTYPES, "pd.array": PD_ARRAYS, "pl.dtype": PL_DTYPES}


def _params(table: dict):
    """The parameter list of a class node: exactly the class's parameters, in its order, each with its spec."""
    def spec(v):
        row = table[untext(v["cls"])]
        return Tup(*[Tup(TextIn(name), sp) for name, sp in row.items()])
    return Dep(spec)


def _class_fields(table: dict) -> dict:
    return {"cls": TextIn(*table), "n": Dep(lambda v: OneOf(len(table[untext(v["cls"])]))), "params": _params(table)}


_COUNT = Int(0)
_I64 = Int(-2 ** 63, 2 ** 63 - 1)
_UNIT = OneOf("s", "ms", "us", "ns")
_NOT_NAT = Int(-2 ** 63 + 1, 2 ** 63 - 1)  # (int64 minimum is NaT: pandas' NPY_NAT)
# a tz-aware timestamp is converted through `datetime` (pandas tslibs/tzconversion.pyx): its instant is held a day
# inside datetime's range, so that every offset under 24 h keeps the wall time representable
_AWARE_US = (86_400 * 10 ** 6 - 62_135_596_800 * 10 ** 6, 253_402_300_799 * 10 ** 6 - 86_400 * 10 ** 6)


def _timestamp_check(v, ctx):
    tz = v["tz"]
    if tz["k"] == "py.none":
        return []
    out = []
    us = v["value"] // 1000 if v["unit"] == "ns" else v["value"] * {"s": 10 ** 6, "ms": 10 ** 3, "us": 1}[v["unit"]]
    if not _AWARE_US[0] <= us <= _AWARE_US[1]:
        out.append("value: a tz-aware instant outside datetime's range")
    if v["fold"] and tz["k"] == "py.reduced" and untext(tz["type"]) == "datetime.timezone":
        out.append("fold: 1 under a fixed offset (no wall time is ambiguous there)")
    return out
_INDEX = Node("pd.index", "pd.rangeindex")
_SHA256 = Hex(32)
_UNOBS_FIELDS = {"n_unobservable": _COUNT, "unobservable": Dep(lambda v: Seq(Text(), v["n_unobservable"]))}

# kind -> (fields, node check)
GRAMMAR: dict[str, tuple[dict, object]] = {
    "unobservable": ({"type": Text(1)}, _unobs_check),
    # ---- Python values
    "py.none": ({}, None),
    "py.bool": ({"v": Bool()}, None),
    "py.int": ({"v": Int()}, None),
    "py.float": ({"bits": Hex(8)}, None),
    "py.complex": ({"re": Hex(8), "im": Hex(8)}, None),
    "py.str": ({"s": Text()}, None),
    "py.bytes": ({"h": HexLP()}, None),
    "py.bytearray": ({"h": HexLP()}, None),
    "py.tuple": ({"n": _COUNT, "items": Dep(lambda v: Seq(ANY, v["n"]))}, None),
    "py.list": ({"n": _COUNT, "items": Dep(lambda v: Seq(ANY, v["n"]))}, None),
    "py.dict": ({"n": _COUNT, "items": Dep(lambda v: Seq(Tup(HASHABLE, ANY), v["n"]))}, _dict_unique),
    "py.set": ({"n": _COUNT, "items": Dep(lambda v: Seq(HASHABLE, v["n"]))}, _sorted_unique),
    "py.frozenset": ({"n": _COUNT, "items": Dep(lambda v: Seq(HASHABLE, v["n"]))}, _sorted_unique),
    "py.reduced": ({"type": TextIn(*REDUCED), "args": Node("py.tuple")}, _reduced_check),
    # ---- numpy
    # (numpy's own description of a dtype: the members of its reduce state, by name; a structured or sub-array
    # dtype has no node)
    "np.dtmeta": ({"user": Node("py.none", "py.dict"), "unit": TextIn(*NP_UNITS), "num": Int(1, 2 ** 31 - 1),
                   "den": OneOf(1), "events": OneOf(1)}, None),
    "np.dtype": (_NP_DTYPE_FIELDS, None),
    "np.scalar": ({"dtype": Node("np.dtype"), "data": Dep(_scalar_data)}, _np_scalar_check),
    "np.ndarray": ({"dtype": Node("np.dtype"), "ndim": _COUNT, "shape": Dep(lambda v: Seq(_COUNT, v["ndim"])),
                    "data": Dep(_ndarray_data)}, None),
    # (pandas' masked arrays: the values of the unmasked slots only; what sits under the mask is not data)
    "np.masked": ({"dtype": Node("np.dtype"), "n": _COUNT, "valid": Dep(lambda v: Bits(v["n"])),
                   "data": Dep(_masked_data)}, None),
    # ---- Arrow (the C Data Interface's schema tree, and the array that follows it)
    "arrow.metadata": ({"n": _COUNT, "items": Dep(lambda v: Seq(Tup(HexLP(), HexLP()), v["n"]))}, None),
    "arrow.field": ({"format": Text(), "name": HexLP(), "flags": Int(0, 7),
                     "metadata": Node("arrow.metadata", "py.none"), "n_children": _COUNT,
                     "children": Dep(lambda v: Seq(Node("arrow.field"), v["n_children"])),
                     "dictionary": Node("arrow.field", "py.none")}, _field_check),
    "arrow.array": (_ARRAY_FIELDS, _arr_check),
    "store.arrow": ({"field": Node("arrow.field"), "array": Dep(lambda v: Under(v["field"]))}, _store_arrow_check),
    # ---- pandas
    "pd.NA": ({}, None),
    "pd.NaT": ({}, None),
    "pd.timestamp": ({"unit": _UNIT, "value": _NOT_NAT, "tz": _TZ, "fold": OneOf(0, 1)}, _timestamp_check),
    "pd.timedelta": ({"unit": _UNIT, "value": _NOT_NAT}, None),
    "pd.dtype": (_class_fields(PD_DTYPES), None),
    "pd.array": ({"cls": TextIn(*PD_ARRAYS), "dtype": Dep(lambda v: Node(*PD_ARRAYS[untext(v["cls"])][0])),
                  "store": Dep(lambda v: Node(PD_ARRAYS[untext(v["cls"])][1]))}, _pd_array_check),
    "pd.rangeindex": ({"start": Int(), "stop": Int(), "step": Int(), "name": HASHABLE}, _range_check),
    # (the Index class is the one pandas builds over that array class: Index.__new__'s dispatch)
    "pd.index": ({"array": Node("pd.array"), "cls": Dep(lambda v: TextIn(PD_ARRAYS[untext(v["array"]["cls"])][2])),
                  "name": HASHABLE}, None),
    "pd.series": ({"name": HASHABLE, "index": _INDEX, "array": Node("pd.array")}, _series_check),
    "pd.frame": ({"index": _INDEX, "columns": _INDEX,
                  "data": Dep(lambda v: Seq(Node("pd.array"), length_of(v["columns"])))}, _frame_check),
    # ---- polars
    "pl.categories": ({"name": Node("py.str"), "namespace": Node("py.str"), "physical": Node("pl.dtype")}, _pl_categories_check),
    "pl.field": ({"name": Text(), "dtype": Node("pl.dtype")}, None),
    "pl.dtype": (_class_fields(PL_DTYPES), _pl_dtype_check),
    "pl.objects": ({"n": _COUNT, "items": Dep(lambda v: Seq(ANY, v["n"]))}, None),
    # (an Object column holds Python objects; every other column is Arrow data)
    "pl.series": ({"name": Text(), "dtype": Node("pl.dtype"),
                   "store": Dep(lambda v: Node("pl.objects" if untext(v["dtype"]["cls"]) == "Object" else "store.arrow"))},
                  _pl_series_check),
    "pl.frame": ({"n": _COUNT, "columns": Dep(lambda v: Seq(Node("pl.series"), v["n"]))}, _pl_frame_check),
    # ---- exceptions: a graph of nodes numbered in discovery order; links are node numbers
    "handle": ({"type": Text(1)}, None),  # a process-local pointer of an admitted library type: recorded as such
    "exc.ref": ({"i": _COUNT}, _ref_check),
    "exc.unset": ({"type": Text(1)}, None),  # a field whose getter raises (an unset `characters_written`)
    "exc.str": ({"by": Text(1), "text": Text()}, None),
    "exc.nostr": ({"why": OneOf("an argument or field is an exception")}, None),
    "exc.node": ({"type": Text(1), "str": Node("exc.str", "exc.nostr", "unobservable"), "args": Node("py.tuple"),
                  "n_fields": _COUNT, "fields": Dep(lambda v: Seq(Tup(Tup(_COUNT, Text(1)), ANY), v["n_fields"])),
                  "attrs": Node("py.dict"), "library": ANY,
                  "cause": Node("exc.ref", "py.none"), "context": Node("exc.ref", "py.none"),
                  "suppress_context": Bool()}, _exc_node_check),
    "exc.graph": ({"n": Int(1), "nodes": Dep(lambda v: Seq(Node("exc.node"), v["n"]))}, _graph_check),
    # ---- the artifact: cells, pins, manifest
    "cell.load_error": ({"entry": Text(), "data": Text(), "load_error": Node("exc.graph"), **_UNOBS_FIELDS}, None),
    "cell.input_error": ({"entry": Text(), "data": Text(), "input_error": Node("exc.graph"), **_UNOBS_FIELDS}, None),
    "cell.executed": ({"entry": Text(), "data": Text(), "input_sha256": _SHA256, "result": ANY,
                       "n_warnings": _COUNT, "warnings": Dep(lambda v: Seq(Text(), v["n_warnings"])),
                       "fallbacks": _COUNT, **_UNOBS_FIELDS}, None),
    "pin": ({"name": Text(1), "rule": OneOf("equal", "seed", "hash-of-seed", "recorded", "fault"), "value": ANY}, None),
    "manifest": ({"format": OneOf(FORMAT), "label": Text(), "cells": _COUNT, "n_outcomes": _COUNT,
                  "outcomes": Dep(lambda v: Seq(Tup(Text(), Int(1)), v["n_outcomes"])), "cells_sha256": _SHA256,
                  "n_control_cells": _COUNT,
                  "control_cells": Dep(lambda v: Seq(Text(), v["n_control_cells"])), "n_pins": _COUNT,
                  "pins": Dep(lambda v: Seq(Node("pin"), v["n_pins"])), "unobservable_cells": _COUNT}, _manifest_check),
}
_NOT_VALUES = {"arrow.field", "arrow.metadata", "arrow.array", "np.dtmeta", "np.dtype", "pd.dtype", "pl.dtype", "pl.field", "pl.categories", "np.masked",
               "store.arrow", "pd.array", "pl.objects", "exc.node", "exc.str", "exc.nostr", "cell.load_error",
               "cell.input_error", "cell.executed", "pin", "manifest"}
# dtype descriptions may appear as PARAMETER values of another dtype, so they are value kinds as well
VALUE_KINDS = frozenset(k for k in GRAMMAR if k not in _NOT_VALUES) | {
    "np.dtype", "pd.dtype", "pl.dtype", "pl.field", "pl.categories", "arrow.field"}
CELL_KINDS = ("cell.load_error", "cell.input_error", "cell.executed")


def _uncounted(spec) -> bool:
    return (type(spec) is Seq and type(spec.n) is not int) or (type(spec) is Tup and any(_uncounted(x) for x in spec.specs))


assert not [(k, f) for k, (fields, _) in GRAMMAR.items() for f, sp in fields.items() if _uncounted(sp)]
assert _prefix_free(GRAMMAR), "a truncated kind name would be another kind"


# ------------------------------------------------------------------------------------------- constructor
def make(kind: str, **fields) -> dict:
    """The ONLY way the writer builds a node: exactly the kind's fields (the values are validated with the whole
    record, by `problems`)."""
    want = GRAMMAR[kind][0]
    if set(fields) != set(want):
        raise TypeError(f"d1_schema.make({kind}): fields {sorted(fields)} != {sorted(want)}")
    return {"k": kind, **fields}


def problems(spec: Spec, value, where: str = "record", ctx: Ctx | None = None) -> list[str]:
    out: list[str] = []
    try:
        spec.check(value, where, out, ctx or Ctx())
    except RecursionError:
        out.append(f"{where}: nested too deeply to validate")
    return out


def value_problems(node, where: str = "value") -> tuple[list[str], list[str]]:
    """(problems, unobservable type names) of a value node."""
    ctx = Ctx()
    return problems(ANY, node, where, ctx), sorted(set(ctx.unobs))


# ------------------------------------------------------------------------------------------- canonical JSON
def json_str(s: str) -> str:
    """A JSON string literal: printable ASCII literal (`"` and `\\` escaped), every other code point as
    `\\uXXXX` UTF-16 units (a lone surrogate as itself), so the line is plain ASCII and valid JSON."""
    out = ['"']
    for ch in s:
        cp = ord(ch)
        if ch == '"' or ch == "\\":
            out.append("\\" + ch)
        elif 0x20 <= cp < 0x7F:
            out.append(ch)
        elif cp > 0xFFFF:
            cp -= 0x10000
            out.append("\\u%04x\\u%04x" % (0xD800 + (cp >> 10), 0xDC00 + (cp & 0x3FF)))
        else:
            out.append("\\u%04x" % cp)
    out.append('"')
    return "".join(out)


def dump(o) -> str:
    """Own writer over exact builtin types (the structure `make` builds); anything else is a bug in the writer."""
    t = type(o)
    if t is str:
        return json_str(o)
    if t is bool:
        return "true" if o else "false"
    if t is int:
        return int.__repr__(o)
    if o is None:
        return "null"
    if t is list or t is tuple:
        return "[" + ",".join([dump(x) for x in o]) + "]"
    if t is dict:
        keys = sorted(o)
        if not all(type(k) is str for k in keys):
            raise TypeError("d1_schema.dump: a non-str key")
        return "{" + ",".join([json_str(k) + ":" + dump(o[k]) for k in keys]) + "}"
    raise TypeError(f"d1_schema.dump: not a structure type: {t.__module__}.{t.__qualname__}")


# ------------------------------------------------------------------------------------------- plain values (pins)
def plain_node(v) -> dict:
    """A pin's value (None / bool / int / str / list / tuple / dict with str keys, nested) as value nodes."""
    t = type(v)
    if v is None:
        return make("py.none")
    if t is bool:
        return make("py.bool", v=v)
    if t is int:
        return make("py.int", v=v)
    if t is str:
        return make("py.str", s=text(v))
    if t is list or t is tuple:
        return make("py.list", n=len(v), items=[plain_node(x) for x in v])
    if t is dict:
        return make("py.dict", n=len(v), items=[[plain_node(k), plain_node(v[k])] for k in sorted(v)])
    raise TypeError(f"d1_schema.plain_node: {t.__name__} is not a pin value type")


def plain(node):
    """The inverse of `plain_node` over a VALID node; a node outside its kinds raises ValueError."""
    k = node["k"]
    if k == "py.none":
        return None
    if k in ("py.bool", "py.int"):
        return node["v"]
    if k == "py.str":
        return untext(node["s"])
    if k == "py.list":
        return [plain(x) for x in node["items"]]
    if k == "py.dict":
        return {plain(a): plain(b) for a, b in node["items"]}
    raise ValueError(f"not a plain value node: {k}")


def pin(name: str, rule: str, value) -> dict:
    return make("pin", name=text(name), rule=rule, value=plain_node(value))


def pin_names(manifest) -> list[str]:
    """The names of every entry of a manifest's pin list that HAS a name, valid pin node or not (so a pin whose
    value or rule is damaged is reported by its own name)."""
    pins = manifest.get("pins") if type(manifest) is dict else None
    out = []
    for p in pins if type(pins) is list else []:
        if type(p) is dict and not problems(Text(), p.get("name")):
            out.append(untext(p["name"]))
    return out


def pins_of(manifest) -> dict:
    """{name: {"rule", "value"}} of a manifest's pins, for every pin that is a well-formed plain-valued pin node
    (the others are reported by `manifest_problems`)."""
    out = {}
    for p in manifest.get("pins", []) if type(manifest) is dict and type(manifest.get("pins")) is list else []:
        if problems(Node("pin"), p):
            continue
        try:
            out[untext(p["name"])] = {"rule": p["rule"], "value": plain(p["value"])}
        except (ValueError, TypeError):
            continue
    return out


# ------------------------------------------------------------------------------------------- cells and manifest
def parse(raw: bytes | None):
    """(object, problem) of one cell line."""
    if raw is None:
        return None, "missing"
    try:
        return json.loads(raw), None
    except (ValueError, RecursionError):
        return None, "unparseable"


def cell_object_problems(cid: str, o) -> list[str]:
    """[] when the parsed object `o` is a complete observation of one outcome of cell `cid`."""
    ctx = Ctx()
    out = problems(Node(*CELL_KINDS), o, "cell", ctx)
    if out:
        return out
    parts = cid.split("|")
    if len(parts) < 3 or untext(o["entry"]) != parts[-2] or untext(o["data"]) != parts[-1]:
        out.append(f"cell: entry/data {untext(o['entry'])!r}/{untext(o['data'])!r} do not match the cell id")
    seen = sorted(set(ctx.unobs))
    if [untext(x) for x in o["unobservable"]] != seen:
        out.append(f"cell.unobservable: lists {o['unobservable']!r:.80}, the observation holds {seen!r:.80}")
    return out


def cell_problems(cid: str, raw: bytes | None) -> list[str]:
    """[] when `raw` is a complete observation of one outcome of cell `cid`; otherwise every problem."""
    o, bad = parse(raw)
    if bad:
        return [bad]
    out = cell_object_problems(cid, o)
    # one observation has ONE byte form: a reordered, re-spaced or duplicated-key line is not the writer's
    if not out and dump(o).encode("utf-8") != raw:
        out.append("cell: not in canonical form (the bytes are not the record's own serialisation)")
    return out


def cell_unobservable(raw: bytes) -> list[str]:
    """The unobservable type names a SCHEMA-VALID cell holds."""
    return [untext(x) for x in json.loads(raw)["unobservable"]]


def outcome(raw: bytes) -> str:
    """The outcome of a SCHEMA-VALID cell."""
    o = json.loads(raw)
    if o["k"] != "cell.executed":
        return o["k"][len("cell."):]
    return "executed:raise" if o["result"]["k"] == "exc.graph" else "executed:value"


def raise_type(raw: bytes) -> str | None:
    """The type name of the exception a SCHEMA-VALID executed cell raised (None when it returned)."""
    o = json.loads(raw)
    r = o.get("result")
    return untext(r["nodes"][0]["type"]) if o["k"] == "cell.executed" and r["k"] == "exc.graph" else None


def census_key(raw: bytes) -> str:
    """The runner's census category of a schema-valid cell (d1_runner.child)."""
    oc = outcome(raw)
    return "value" if oc == "executed:value" else "raise:" + raise_type(raw) if oc == "executed:raise" else oc


def fallbacks(raw: bytes) -> int | None:
    """The fallback count of a SCHEMA-VALID cell; None when the cell did not execute (never read as 0)."""
    o = json.loads(raw)
    return o["fallbacks"] if o["k"] == "cell.executed" else None


def manifest_problems(m, raw: bytes | None = None) -> list[str]:
    """[] when `m` is a valid manifest node (and, given the file's bytes, when they are its canonical form)."""
    out = problems(Node("manifest"), m, "manifest")
    if not out and raw is not None and dump(m).encode("utf-8") + b"\n" != raw:
        out.append("manifest: not in canonical form (the bytes are not the record's own serialisation)")
    return out


SENTINELS = ("UNPINNED", "UNKNOWN", "NOT FRESH", "ERROR")  # a pin value that says the observation is absent


def sentinel(v) -> str | None:
    """The sentinel a pin value carries (at its top level or as a prefix), or None."""
    if type(v) is str:
        for s in SENTINELS:
            if v == s or v.startswith(s + " "):
                return s
    return None


def outcome_or_none(cid: str, raw: bytes | None) -> str | None:
    """The outcome of a schema-valid cell, None for an incomplete one (which the comparator already refuses)."""
    return None if cell_problems(cid, raw) else outcome(raw)
